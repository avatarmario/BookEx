from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Book, Comment, Rating


class CommentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = get_user_model().objects.create_user(username="reader")
        cls.other_user = get_user_model().objects.create_user(username="other-reader")
        cls.book = Book.objects.create(name="Django Book", price="12.00")
        cls.other_book = Book.objects.create(name="Another Book", price="7.00")

    def setUp(self):
        self.detail_url = reverse("book_detail", args=[self.book.pk])
        self.comments_url = reverse("book_detail", args=[self.book.pk], fragment="comments")
        self.create_url = reverse("comment_create", args=[self.book.pk])

    def add_comment(self, body="My comment", *, book=None):
        return Comment.objects.create(book=book or self.book, author=self.author, body=body)

    def test_visitors_see_only_this_books_comments_in_creation_order(self):
        older = self.add_comment("Older comment")
        newer = self.add_comment("Good read\n<script>alert(1)</script>")
        tied = self.add_comment("Same timestamp as newer")
        self.add_comment("Comment on another book", book=self.other_book)
        Comment.objects.filter(pk=tied.pk).update(created_at=newer.created_at)
        Comment.objects.filter(pk=older.pk).update(updated_at=newer.created_at + timedelta(seconds=1))

        response = self.client.get(self.detail_url)

        self.assertEqual(list(response.context["comments"]), [tied, newer, older])
        self.assertContains(response, "reader")
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertContains(response, "<time")
        self.assertContains(response, 'Edited <time', count=1)
        self.assertContains(response, "to post a comment.")
        self.assertNotContains(response, reverse("comment_edit", args=[self.book.pk, newer.pk]))
        self.assertNotContains(response, reverse("comment_delete", args=[self.book.pk, newer.pk]))
        self.assertNotContains(response, "Comment on another book")

    def test_empty_state_and_authenticated_creation(self):
        self.assertContains(self.client.get(self.detail_url), "No comments yet.")
        self.client.force_login(self.author)

        response = self.client.post(
            self.create_url,
            {"body": "  First line\nSecond line  ", "book": self.other_book.pk, "author": self.other_user.pk},
        )

        self.assertRedirects(response, self.comments_url)
        comment = Comment.objects.get()
        self.assertEqual(comment.body, "First line\nSecond line")
        self.assertEqual(comment.book, self.book)
        self.assertEqual(comment.author, self.author)
        self.assertIsNotNone(comment.created_at)
        self.assertIsNone(comment.updated_at)

    def test_invalid_create_preserves_input_and_rating_state(self):
        Rating.objects.create(book=self.book, user=self.author, score=4)
        self.client.force_login(self.author)

        for body, code in (("  \n  ", "required"), ("x" * 2001, "max_length")):
            with self.subTest(code=code):
                response = self.client.post(self.create_url, {"body": body})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["comment_form"].has_error("body", code))
                self.assertEqual(response.context["comment_form"]["body"].value(), body)
                self.assertContains(response, "Please correct the form")
                self.assertContains(response, "Update your rating")
        self.assertFalse(Comment.objects.exists())
        self.assertEqual(Rating.objects.get().score, 4)

    def test_ratings_still_submit_and_leave_comment_form_unbound(self):
        self.client.force_login(self.author)
        self.add_comment()

        self.assertRedirects(self.client.post(self.detail_url, {"score": 5}), self.detail_url)
        response = self.client.post(self.detail_url, {"score": 6})

        self.assertTrue(response.context["rating_form"].has_error("score"))
        self.assertFalse(response.context["comment_form"].is_bound)
        self.assertEqual(Rating.objects.get().score, 5)
        self.assertEqual(Comment.objects.count(), 1)

    def test_author_can_edit_and_delete_comment(self):
        comment = self.add_comment()
        edit_url = reverse("comment_edit", args=[self.book.pk, comment.pk])
        delete_url = reverse("comment_delete", args=[self.book.pk, comment.pk])
        self.client.force_login(self.author)

        detail = self.client.get(self.detail_url)
        self.assertContains(detail, edit_url)
        self.assertContains(detail, delete_url)
        self.assertContains(self.client.get(edit_url), comment.body)
        invalid = self.client.post(edit_url, {"body": " "})
        self.assertTrue(invalid.context["form"].has_error("body", "required"))
        self.assertEqual(Comment.objects.get().body, "My comment")

        updated = self.client.post(edit_url, {"body": "x" * 2000, "author": self.other_user.pk})
        self.assertRedirects(updated, self.comments_url)
        edited = Comment.objects.get(pk=comment.pk)
        self.assertEqual(edited.body, "x" * 2000)
        self.assertEqual(edited.author, self.author)
        self.assertEqual(edited.created_at, comment.created_at)
        self.assertGreaterEqual(edited.updated_at, comment.created_at)
        self.assertLessEqual(edited.updated_at, timezone.now())
        self.assertContains(self.client.get(self.detail_url), "Edited <time")

        self.assertEqual(self.client.get(delete_url).status_code, 405)
        self.assertRedirects(self.client.post(delete_url), self.comments_url)
        self.assertFalse(Comment.objects.exists())

    def test_guest_non_author_and_mismatched_book_permissions(self):
        comment = self.add_comment()
        edit_url = reverse("comment_edit", args=[self.book.pk, comment.pk])
        delete_url = reverse("comment_delete", args=[self.book.pk, comment.pk])

        self.assertRedirects(self.client.get(edit_url), reverse("login") + "?next=" + edit_url)
        for url in (self.create_url, delete_url):
            response = self.client.post(url, {"body": "Rejected"})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, reverse("login") + "?next=" + self.detail_url + "%23comments")

        self.client.force_login(self.other_user)
        self.assertNotContains(self.client.get(self.detail_url), edit_url)
        self.assertNotContains(self.client.get(self.detail_url), delete_url)
        self.assertEqual(self.client.get(edit_url).status_code, 404)
        self.assertEqual(self.client.post(edit_url, {"body": "Rejected"}).status_code, 404)
        self.assertEqual(self.client.post(delete_url).status_code, 404)

        self.client.force_login(self.author)
        for name in ("comment_edit", "comment_delete"):
            wrong_book_url = reverse(name, args=[self.other_book.pk, comment.pk])
            self.assertEqual(self.client.post(wrong_book_url, {"body": "Rejected"}).status_code, 404)
        self.assertEqual(self.client.get(self.create_url).status_code, 405)
        self.assertEqual(Comment.objects.get().body, comment.body)

    def test_comment_writes_require_csrf(self):
        comment = self.add_comment()
        edit_url = reverse("comment_edit", args=[self.book.pk, comment.pk])
        delete_url = reverse("comment_delete", args=[self.book.pk, comment.pk])
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.author)

        for url in (self.create_url, edit_url, delete_url):
            self.assertEqual(client.post(url, {"body": "Rejected"}).status_code, 403)
        self.assertEqual(Comment.objects.get().body, comment.body)

        client.get(self.detail_url)
        token = client.cookies["csrftoken"].value
        self.assertRedirects(
            client.post(self.create_url, {"body": "Accepted", "csrfmiddlewaretoken": token}),
            self.comments_url,
        )

    def test_removing_book_or_author_cascades_comments(self):
        self.add_comment()
        self.add_comment(book=self.other_book)

        self.book.delete()
        self.assertEqual(Comment.objects.get().book, self.other_book)

        self.author.delete()
        self.assertFalse(Comment.objects.exists())
        self.assertTrue(Book.objects.filter(pk=self.other_book.pk).exists())
