from decimal import Decimal
from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from .models import MAX_CART_QUANTITY, Book, CartItem, MainMenu


class CartTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.shopper = users.create_user(username="shopper")
        cls.lister = users.create_user(username="lister")
        cls.book = Book.objects.create(name="<Used book>", price="12.30", username=cls.lister)
        cls.other_book = Book.objects.create(name="Older listing", price="0.07")

    def setUp(self):
        self.client.force_login(self.shopper)
        self.cart_url = reverse("cart")
        self.checkout_url = reverse("cart_checkout")
        self.detail_url = reverse("book_detail", args=[self.book.pk])
        self.add_url = reverse("cart_add", args=[self.book.pk])
        self.update_url = reverse("cart_update", args=[self.book.pk])
        self.remove_url = reverse("cart_remove", args=[self.book.pk])
        self.search_url = f'{reverse("search_books")}?q=Used+book&sort=title'
        self.book_pages = (self.detail_url, reverse("displaybooks"), self.search_url)

    def test_book_pages_show_the_current_users_cart_state(self):
        CartItem.objects.create(user=self.lister, book=self.book)
        for url in self.book_pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, f'method="post" action="{self.add_url}"')
                self.assertContains(response, 'aria-label="Add to Cart: &lt;Used book&gt;"')

        self.assertRedirects(self.client.post(self.add_url), self.cart_url)
        for url in self.book_pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(
                    response, f'href="{self.cart_url}" aria-label="In Cart: &lt;Used book&gt;">In Cart</a>'
                )
                self.assertNotContains(response, f'action="{self.add_url}"')

        self.assertRedirects(self.client.post(self.remove_url), self.cart_url)
        self.assertContains(self.client.get(self.search_url), f'action="{self.add_url}"')

    def test_cart_shows_live_decimal_totals_and_listing_information(self):
        self.assertContains(self.client.get(self.detail_url), f'action="{self.add_url}"')
        self.assertRedirects(self.client.post(self.add_url), self.cart_url)
        self.assertRedirects(self.client.post(self.update_url, {"quantity": 3}), self.cart_url)
        self.client.post(reverse("cart_add", args=[self.other_book.pk]))

        response = self.client.get(self.cart_url)
        self.assertEqual(response.context["cart"].item_count, 4)
        self.assertEqual(response.context["cart"].total, Decimal("36.97"))
        for markup in (
            f'href="{self.detail_url}">&lt;Used book&gt;</a>',
            'data-label="Lister">lister</td>',
            'data-label="Lister">Unavailable</td>',
            'data-label="Price">$12.30</td>',
            f'action="{self.update_url}"',
            'data-label="Subtotal">$36.90</td>',
            'data-label="Subtotal">$0.07</td>',
            '<strong>Total $36.97</strong> for 4 items',
        ):
            self.assertContains(response, markup)

        Book.objects.filter(pk=self.book.pk).update(price=Decimal("15.00"))
        self.assertContains(self.client.get(self.cart_url), 'Total $45.07')

    def test_repeat_add_preserves_quantity_and_repeat_remove_is_safe(self):
        self.client.post(self.add_url)
        item = CartItem.objects.get()
        self.assertEqual(item.quantity, 1)
        self.assertIsNotNone(item.added_at)
        self.client.post(self.update_url, {"quantity": 2})
        response = self.client.post(self.add_url, follow=True)
        self.assertContains(response, "This book is already in your cart.")
        item.refresh_from_db()
        self.assertEqual(item.quantity, 2)
        self.assertEqual(CartItem.objects.count(), 1)
        for _ in range(2):
            self.assertRedirects(self.client.post(self.remove_url), self.cart_url)
        response = self.client.get(self.cart_url)
        self.assertContains(response, "Your cart is empty.")
        self.assertContains(response, '<strong>Total $0.00</strong> for 0 items')
        self.assertNotContains(response, "Preview demo checkout")
        self.assertTrue(Book.objects.filter(pk=self.book.pk).exists())

    def test_invalid_quantity_preserves_form_value_and_saved_cart(self):
        self.client.post(self.add_url)
        for quantity in ("", "0", "-1", "1.5", str(MAX_CART_QUANTITY + 1), "<invalid>"):
            with self.subTest(quantity=quantity):
                response = self.client.post(self.update_url, {"quantity": quantity})
                self.assertContains(response, "Please correct the form", status_code=400)
                _, form = response.context["rows"][0]
                self.assertEqual(form["quantity"].value(), quantity)
                self.assertTrue(form["quantity"].errors)
                self.assertEqual(response.context["cart"].item_count, 1)
                self.assertEqual(CartItem.objects.get().quantity, 1)

    def test_users_cannot_add_their_own_listing(self):
        self.client.force_login(self.lister)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "This is your listing.")
        for url in self.book_pages:
            with self.subTest(url=url):
                self.assertNotContains(self.client.get(url), f'action="{self.add_url}"')
        response = self.client.post(self.add_url, follow=True)
        self.assertRedirects(response, self.detail_url)
        self.assertContains(response, "You cannot add your own listing")
        self.assertFalse(CartItem.objects.exists())

    def test_book_deletion_clears_cart_and_stale_forms_are_handled(self):
        self.client.post(self.add_url)
        self.book.delete()

        self.assertFalse(CartItem.objects.exists())
        self.assertRedirects(self.client.post(self.remove_url), self.cart_url)
        response = self.client.post(self.update_url, {"quantity": 2}, follow=True)
        self.assertContains(response, "This listing is no longer in your cart.")
        self.assertFalse(CartItem.objects.exists())
        response = self.client.post(self.add_url, follow=True)
        self.assertContains(response, "This listing is no longer available.")
        self.assertContains(response, "Your cart is empty.")

    def test_cart_is_private_and_mutations_use_the_authenticated_account(self):
        CartItem.objects.create(user=self.lister, book=self.book)
        self.assertContains(self.client.get(self.cart_url), "Your cart is empty.")

        self.client.post(self.update_url, {"user": self.lister.pk, "quantity": 5})
        self.assertEqual(CartItem.objects.get().quantity, 1)
        self.client.post(self.add_url, {"user": self.lister.pk})
        self.assertEqual(CartItem.objects.count(), 2)
        self.client.post(self.update_url, {"user": self.lister.pk, "quantity": 5})
        self.assertEqual(CartItem.objects.get(user=self.shopper).quantity, 5)
        self.assertEqual(CartItem.objects.get(user=self.lister).quantity, 1)
        self.client.post(self.remove_url, {"user": self.lister.pk})
        self.assertEqual(list(CartItem.objects.values_list("user_id", flat=True)), [self.lister.pk])

    def test_guests_are_sent_to_login_with_a_viewable_return_page(self):
        self.client.logout()
        login_url = reverse("login")
        self.assertRedirects(self.client.get(self.cart_url), f"{login_url}?next={self.cart_url}")
        self.assertRedirects(self.client.get(self.checkout_url), f"{login_url}?next={self.checkout_url}")
        self.assertRedirects(self.client.post(self.add_url), f"{login_url}?next={self.detail_url}")
        self.assertRedirects(self.client.post(self.update_url), f"{login_url}?next={self.cart_url}")
        self.assertRedirects(self.client.post(self.remove_url), f"{login_url}?next={self.cart_url}")
        for url in (self.detail_url, self.search_url):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(
                    response, f'href="{login_url}?next={quote(url, safe="")}">Log in to add to cart</a>'
                )
                self.assertNotContains(response, f'action="{self.add_url}"')
        browse_url = reverse("displaybooks")
        self.assertRedirects(self.client.get(browse_url), f"{login_url}?next={browse_url}")
        self.assertFalse(CartItem.objects.exists())

    def test_cart_writes_require_post_and_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.shopper)
        for url in (self.add_url, self.update_url, self.remove_url):
            self.assertEqual(client.get(url).status_code, 405)
            self.assertEqual(client.post(url).status_code, 403)
        self.assertFalse(CartItem.objects.exists())

        client.get(self.detail_url)
        data = {"csrfmiddlewaretoken": client.cookies["csrftoken"].value, "quantity": 2}
        for url in (self.add_url, self.update_url, self.remove_url):
            self.assertRedirects(client.post(url, data), self.cart_url)
        self.assertFalse(CartItem.objects.exists())

    def test_database_guards_against_duplicate_items_and_cascades_user_deletion(self):
        CartItem.objects.create(user=self.shopper, book=self.book)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CartItem.objects.create(user=self.shopper, book=self.book)
        for quantity in (0, MAX_CART_QUANTITY + 1):
            with self.subTest(quantity=quantity):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    CartItem.objects.filter(user=self.shopper, book=self.book).update(quantity=quantity)
        self.shopper.delete()
        self.assertFalse(CartItem.objects.exists())
        self.assertTrue(Book.objects.filter(pk=self.book.pk).exists())

    def test_checkout_is_read_only_and_uses_the_current_users_cart(self):
        CartItem.objects.create(user=self.lister, book=self.other_book)
        CartItem.objects.create(user=self.shopper, book=self.book, quantity=2)
        self.assertContains(self.client.get(self.cart_url), f'href="{self.checkout_url}"')

        response = self.client.get(self.checkout_url)
        self.assertContains(response, "Demo checkout")
        self.assertContains(response, "This demo creates no orders and charges no money.")
        self.assertContains(response, "&lt;Used book&gt; × 2")
        self.assertContains(response, "$24.60")
        self.assertContains(response, 'value="Demo payment method" disabled')
        self.assertContains(response, 'disabled>Place demo order (disabled)')
        self.assertNotContains(response, self.other_book.name)
        self.assertEqual(self.client.post(self.checkout_url).status_code, 405)
        self.assertEqual(CartItem.objects.get(user=self.shopper).quantity, 2)
        self.assertEqual(CartItem.objects.count(), 2)

    def test_empty_checkout_can_return_to_cart(self):
        response = self.client.get(self.checkout_url)
        self.assertContains(response, "Your cart is empty.")
        self.assertContains(response, "Total for 0 items")
        self.assertContains(response, f'href="{self.cart_url}">Back to cart')

    def test_primary_cart_link_shows_current_page_and_private_count(self):
        MainMenu.objects.create(item="Shopping cart", link="cart/")
        CartItem.objects.create(user=self.shopper, book=self.book, quantity=2)
        CartItem.objects.create(user=self.shopper, book=self.other_book, quantity=1)
        CartItem.objects.create(user=self.lister, book=self.book, quantity=5)
        response = self.client.get(self.cart_url)
        self.assertContains(response, f'href="{self.cart_url}"', count=1)
        self.assertContains(response, f'href="{self.cart_url}" aria-current="page" aria-label="Cart, 3 items"')
        self.assertContains(response, '<span class="pf-v6-c-badge pf-m-read" aria-hidden="true">3</span>')
        self.assertContains(self.client.get(reverse("index")), 'aria-label="Cart, 3 items"')

        self.client.logout()
        response = self.client.get(reverse("index"))
        self.assertContains(response, f'href="{self.cart_url}"', count=1)
        self.assertNotContains(response, 'aria-label="Cart,')
