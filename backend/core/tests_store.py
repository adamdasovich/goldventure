"""
Store cart: the guest cart a visitor filled before signing in is merged
into their account's cart on the first authenticated cart request
(`core.views.store.merge_anonymous_cart`, called from `_existing_cart` and
`get_or_create_cart`). The API is JWT-authenticated, so these tests drive
the session the way the SPA does: an anonymous `add` mints the session
cookie, the test client keeps sending it, then the user is authenticated.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import StoreCart, StoreCartItem, StoreCategory, StoreProduct

User = get_user_model()


class CartMergeOnLoginTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="buyer", email="buyer@example.com",
                                             password="a-long-enough-password")
        category = StoreCategory.objects.create(name="Core", slug="core")
        self.hat = StoreProduct.objects.create(category=category, name="Hat", slug="hat",
                                               description="x", price_cents=2500, inventory_count=10)
        self.mug = StoreProduct.objects.create(category=category, name="Mug", slug="mug",
                                               description="x", price_cents=1500, inventory_count=10)
        self.client = APIClient()

    def _add_as_guest(self, product, quantity):
        res = self.client.post("/api/store/cart/add/",
                               {"product_id": product.id, "quantity": quantity}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        guest = StoreCart.objects.get(user=None)
        self.assertTrue(guest.session_key)
        self.assertIn("sessionid", self.client.cookies)
        return guest

    def test_guest_items_merge_into_the_users_cart_summing_quantities(self):
        guest = self._add_as_guest(self.hat, 2)
        user_cart = StoreCart.objects.create(user=self.user)
        StoreCartItem.objects.create(cart=user_cart, product=self.hat, quantity=1)
        StoreCartItem.objects.create(cart=user_cart, product=self.mug, quantity=1)

        self.client.force_authenticate(self.user)
        res = self.client.get("/api/store/cart/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["id"], user_cart.id)
        by_product = {item["product"]["id"] if isinstance(item["product"], dict) else item["product"]:
                      item["quantity"] for item in res.data["items"]}
        self.assertEqual(by_product.get(self.hat.id), 3, "2 guest + 1 already in the account")
        self.assertEqual(by_product.get(self.mug.id), 1)
        self.assertFalse(StoreCart.objects.filter(id=guest.id).exists(), "guest cart deleted")
        self.assertEqual(StoreCart.objects.filter(user=self.user).count(), 1)
        self.assertEqual(StoreCartItem.objects.filter(cart=user_cart).count(), 2)

    def test_a_user_without_a_cart_adopts_the_guest_cart(self):
        guest = self._add_as_guest(self.mug, 1)

        self.client.force_authenticate(self.user)
        res = self.client.get("/api/store/cart/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["id"], guest.id)
        guest.refresh_from_db()
        self.assertEqual(guest.user_id, self.user.id)
        self.assertEqual(guest.session_key, "", "no longer findable as a guest cart")
        self.assertEqual(res.data["item_count"], 1)

    def test_merge_also_runs_on_a_write(self):
        guest = self._add_as_guest(self.hat, 1)
        self.client.force_authenticate(self.user)
        res = self.client.post("/api/store/cart/add/",
                               {"product_id": self.mug.id, "quantity": 1}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        cart = StoreCart.objects.get(user=self.user)
        self.assertEqual(cart.id, guest.id)
        self.assertEqual(cart.items.count(), 2)
        self.assertFalse(StoreCart.objects.filter(user=None).exists())

    def test_nothing_to_merge_leaves_the_empty_response_alone(self):
        self.client.force_authenticate(self.user)
        res = self.client.get("/api/store/cart/")
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.data["id"])
        self.assertEqual(res.data["items"], [])
        self.assertFalse(StoreCart.objects.exists(), "a read never creates a cart")

    def test_merge_is_idempotent_for_the_second_request(self):
        self._add_as_guest(self.hat, 2)
        self.client.force_authenticate(self.user)
        first = self.client.get("/api/store/cart/").data
        second = self.client.get("/api/store/cart/").data
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["item_count"], 2)
        self.assertEqual(StoreCart.objects.count(), 1)
