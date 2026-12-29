from decimal import Decimal
from urllib.parse import parse_qs, urlparse

from django.core import mail
from django.core.cache import cache
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework import status
from rest_framework.test import APIClient

from app.models import (
    Cart,
    CartItem,
    Category,
    Delivery,
    Order,
    OrderItem,
    Payment,
    Product,
)
from app.views import create_jwt_token
from app.email_notifications import send_order_status_notification


class WebSaleAPITestCase(TestCase):
    def setUp(self):
        self.client = APIClient()

        # Create Category
        self.category = Category.objects.create(
            name="Electronics",
            slug="electronics",
            description="Electronic gadgets",
        )

        # Create Product
        self.product = Product.objects.create(
            category=self.category,
            name="Test Headphones",
            slug="test-headphones",
            description="High quality sound",
            price=Decimal("99.99"),
            original_price=Decimal("129.99"),
            stock=10,
            is_active=True,
        )

    def test_01_api_root(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "online")
        self.assertIn("endpoints", response.data)

    def test_02_product_list_and_filter(self):
        # List products
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get("results", response.data)
        self.assertGreaterEqual(len(results), 1)

        # Search products
        search_res = self.client.get("/api/products/?search=Headphones")
        search_results = search_res.data.get("results", search_res.data)
        self.assertEqual(len(search_results), 1)

    def test_staff_can_save_product_image_url_or_base64(self):
        admin = User.objects.create_user(username="image-manager", password="AdminPassword123!", is_staff=True)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(admin)}")
        product_data = {
            "name": "Image Upload Product",
            "category": self.category.id,
            "price": "12.00",
            "stock": 2,
            "image_url": "data:image/png;base64,aGVsbG8=",
        }

        response = self.client.post("/api/products/", product_data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertRegex(response.data["image_url"], r"^/api/media/uploads/\w+\.png$")
        self.assertEqual(self.client.get(response.data["image_url"]).status_code, 200)
        self.assertEqual(
            Product.objects.get(id=response.data["id"]).image_url,
            response.data["image_url"],
        )

        response = self.client.patch(
            f"/api/products/{response.data['id']}/",
            {"image_url": "https://example.com/product.png"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["image_url"], "https://example.com/product.png")

    def test_product_image_rejects_invalid_base64(self):
        admin = User.objects.create_user(username="invalid-image-manager", password="AdminPassword123!", is_staff=True)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(admin)}")

        response = self.client.post(
            "/api/products/",
            {
                "name": "Invalid Image Product",
                "price": "12.00",
                "stock": 2,
                "image_url": "data:image/png;base64,not-valid-base64!",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("image_url", response.data)

    def test_03_user_register_and_login(self):
        # Register
        reg_data = {
            "username": "johndoe",
            "password": "Password123!",
            "email": "john@example.com",
            "first_name": "John",
            "last_name": "Doe",
            "phone": "9998887776",
            "address": "123 Main St",
            "city": "Mumbai",
            "state": "Maharashtra",
            "postal_code": "400001",
        }
        reg_res = self.client.post("/api/auth/register/", reg_data, format="json")
        self.assertEqual(reg_res.status_code, status.HTTP_201_CREATED)
        self.assertIn("token", reg_res.data)
        self.assertFalse(reg_res.data["user"]["is_staff"])
        self.assertFalse(reg_res.data["user"]["is_superuser"])

        # Login
        login_res = self.client.post(
            "/api/auth/login/",
            {"username": "johndoe", "password": "Password123!"},
            format="json",
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        token = login_res.data["token"]

        # Profile with JWT
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        profile_res = self.client.get("/api/auth/profile/")
        self.assertEqual(profile_res.status_code, status.HTTP_200_OK)
        self.assertEqual(profile_res.data["username"], "johndoe")

    def test_superuser_can_manage_users_but_staff_cannot(self):
        customer = User.objects.create_user(username="managed-customer", password="Password123!")
        staff = User.objects.create_user(
            username="regular-staff", password="Password123!", is_staff=True
        )

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(customer)}")
        self.assertEqual(self.client.get("/api/auth/users/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.patch(
                f"/api/auth/users/{customer.id}/",
                {"is_staff": True},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(staff)}")
        self.assertEqual(self.client.get("/api/auth/users/").status_code, status.HTTP_403_FORBIDDEN)

        superuser = User.objects.create_superuser(
            username="user-admin", email="admin@example.com", password="Password123!"
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(superuser)}")
        response = self.client.get("/api/auth/users/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), User.objects.count())
        self.assertNotIn("password", response.data[0])

        response = self.client.patch(
            f"/api/auth/users/{customer.id}/",
            {"is_staff": True, "is_superuser": True},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        customer.refresh_from_db()
        self.assertTrue(customer.is_staff)
        self.assertTrue(customer.is_superuser)

        response = self.client.patch(
            f"/api/auth/users/{superuser.id}/",
            {"is_active": False},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_URL="http://localhost:3000",
    )
    def test_password_reset_request_and_confirmation(self):
        user = User.objects.create_user(
            username="reset-customer",
            email="reset@example.com",
            password="OriginalPassword123!",
        )

        unknown_response = self.client.post(
            "/api/auth/password-reset/",
            {"email": "unknown@example.com"},
            format="json",
        )
        response = self.client.post(
            "/api/auth/password-reset/",
            {"email": "RESET@example.com"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, unknown_response.data)
        self.assertEqual(len(mail.outbox), 1)

        reset_link = next(
            line for line in mail.outbox[0].body.splitlines() if line.startswith("http")
        )
        reset_url = urlparse(reset_link)
        reset_params = parse_qs(reset_url.query)
        self.assertEqual(reset_url.path, "/reset-password")
        confirm_response = self.client.post(
            "/api/auth/password-reset/confirm/",
            {
                "uid": reset_params["uid"][0],
                "token": reset_params["token"][0],
                "new_password": "NewUniquePassword847!",
            },
            format="json",
        )
        self.assertEqual(confirm_response.status_code, status.HTTP_200_OK)
        user.refresh_from_db()
        self.assertTrue(user.check_password("NewUniquePassword847!"))

        expired_response = self.client.post(
            "/api/auth/password-reset/confirm/",
            {
                "uid": reset_params["uid"][0],
                "token": reset_params["token"][0],
                "new_password": "AnotherUniquePassword847!",
            },
            format="json",
        )
        self.assertEqual(expired_response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_04_add_to_cart_and_view_cart(self):
        session_id = "test-session-cart-1"

        # Add to cart
        add_res = self.client.post(
            "/api/cart/add/",
            {"product_id": self.product.id, "quantity": 2, "session_id": session_id},
            format="json",
        )
        self.assertEqual(add_res.status_code, status.HTTP_200_OK)
        cart_data = add_res.data["cart"]
        self.assertEqual(cart_data["total_items"], 2)

        register_res = self.client.post(
            "/api/auth/register/",
            {
                "username": "cart-customer",
                "password": "Password123!",
                "email": "cart@example.com",
                "session_id": session_id,
            },
            format="json",
        )
        self.assertEqual(register_res.status_code, status.HTTP_201_CREATED)
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {register_res.data['token']}",
        )

        # View cart
        view_res = self.client.get(f"/api/cart/?session_id={session_id}")
        self.assertEqual(view_res.status_code, status.HTTP_200_OK)
        self.assertEqual(view_res.data["total_items"], 2)
        self.assertEqual(Decimal(str(view_res.data["total_amount"])), Decimal("199.98"))

    def test_05_taking_order_workflow(self):
        session_id = "test-session-order-1"

        # 1. Add to cart
        self.client.post(
            "/api/cart/add/",
            {"product_id": self.product.id, "quantity": 2, "session_id": session_id},
            format="json",
        )

        initial_stock = self.product.stock

        # 2. Place Order
        order_payload = {
            "session_id": session_id,
            "shipping_name": "Jane Doe",
            "shipping_email": "jane@example.com",
            "shipping_phone": "+91 9123456789",
            "shipping_address": "Flat 402, Sunshine Apts, Ring Road",
            "shipping_city": "Bengaluru",
            "shipping_state": "Karnataka",
            "shipping_postal_code": "560034",
            "shipping_country": "India",
            "payment_method": "COD",
        }
        order_res = self.client.post("/api/orders/create/", order_payload, format="json")
        self.assertEqual(order_res.status_code, status.HTTP_201_CREATED)
        order_data = order_res.data["order"]

        order_number = order_data["order_number"]
        self.assertTrue(order_number.startswith("WS-"))
        self.assertEqual(order_data["status"], "PENDING")

        # Verify stock decremented
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, initial_stock - 2)

        # Verify Payment and Delivery entities automatically created
        self.assertIsNotNone(order_data.get("payment"))
        self.assertEqual(order_data["payment"]["payment_status"], "PENDING")

        self.assertIsNotNone(order_data.get("delivery"))
        self.assertEqual(order_data["delivery"]["status"], "PENDING")
        tracking_number = order_data["delivery"]["tracking_number"]
        self.assertTrue(tracking_number.startswith("TRK-"))

        # A staff member records payment collected for the COD order.
        admin = User.objects.create_user(
            username="store-admin",
            password="AdminPassword123!",
            is_staff=True,
        )
        login_res = self.client.post(
            "/api/auth/login/",
            {"username": "store-admin", "password": "AdminPassword123!"},
            format="json",
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        self.assertTrue(login_res.data["user"]["is_staff"])
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_res.data['token']}")

        # 3. Record payment
        pay_res = self.client.post(
            "/api/payments/process/",
            {
                "order_number": order_number,
                "payment_status": "COMPLETED",
                "transaction_id": "UPI-TXN-123456",
            },
            format="json",
        )
        self.assertEqual(pay_res.status_code, status.HTTP_200_OK)
        self.assertEqual(pay_res.data["payment"]["payment_status"], "COMPLETED")
        self.assertEqual(pay_res.data["order_status"], "CONFIRMED")

        # 4. Delivery Tracking
        track_res = self.client.get(f"/api/deliveries/track/{tracking_number}/")
        self.assertEqual(track_res.status_code, status.HTTP_200_OK)
        self.assertEqual(track_res.data["tracking_number"], tracking_number)
        self.assertEqual(track_res.data["order_number"], order_number)

        # 5. Update Delivery Status
        delivery_id = order_data["delivery"]["id"]
        update_del_res = self.client.patch(
            f"/api/deliveries/{delivery_id}/update-status/",
            {
                "status": "DELIVERED",
                "current_location": "Customer Doorstep, Bengaluru",
                "status_notes": "Delivered and signed by customer",
            },
            format="json",
        )
        self.assertEqual(update_del_res.status_code, status.HTTP_200_OK)
        self.assertEqual(update_del_res.data["delivery"]["status"], "DELIVERED")

        # Verify order is now marked DELIVERED
        order = Order.objects.get(order_number=order_number)
        self.assertEqual(order.status, "DELIVERED")

    def test_staff_permissions_and_customer_order_isolation(self):
        response = self.client.get("/api/orders/")
        self.assertNotEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.post(
            "/api/payments/process/",
            {"order_number": "unknown", "payment_status": "COMPLETED"},
            format="json",
        )
        self.assertNotEqual(response.status_code, status.HTTP_200_OK)

        customer = User.objects.create_user(username="customer", password="Password123!")
        other_customer = User.objects.create_user(username="other", password="Password123!")
        order = Order.objects.create(
            user=customer,
            total_amount=Decimal("10.00"),
            shipping_name="Customer",
            shipping_email="customer@example.com",
            shipping_phone="9999999999",
            shipping_address="1 Main Street",
            shipping_city="Mumbai",
            shipping_state="Maharashtra",
            shipping_postal_code="400001",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(other_customer)}")
        response = self.client.get(f"/api/orders/{order.order_number}/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        response = self.client.post("/api/categories/", {"name": "Forbidden"}, format="json")
        self.assertNotEqual(response.status_code, status.HTTP_201_CREATED)

        admin = User.objects.create_user(username="manager", password="Password123!", is_staff=True)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(admin)}")
        response = self.client.patch(
            f"/api/orders/{order.order_number}/status/",
            {"status": "PROCESSING"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["order"]["status"], "PROCESSING")

        response = self.client.post("/api/categories/", {"name": "Staff category"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        DEFAULT_FROM_EMAIL="extrauserdata@gmail.com",
        EMAIL_HOST_USER="extrauserdata@gmail.com",
        EMAIL_HOST_PASSWORD="test-app-password",
    )
    def test_order_status_milestones_email_customer_without_duplicates(self):
        order = Order.objects.create(
            total_amount=Decimal("10.00"),
            shipping_name="Mail Customer",
            shipping_email="customer@example.com",
            shipping_phone="9999999999",
            shipping_address="1 Main Street",
            shipping_city="Mumbai",
            shipping_state="Maharashtra",
            shipping_postal_code="400001",
        )
        Payment.objects.create(order=order, amount=order.total_amount)
        delivery = Delivery.objects.create(
            order=order,
            delivery_address="1 Main Street, Mumbai",
        )
        admin = User.objects.create_user(username="email-manager", is_staff=True)
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(admin)}",
        )

        confirmed = self.client.post(
            "/api/payments/process/",
            {"order_number": order.order_number, "payment_status": "COMPLETED"},
            format="json",
        )
        self.assertEqual(confirmed.status_code, status.HTTP_200_OK)
        self.assertEqual(confirmed.data["email_notification"], "sent")

        repeated_confirmation = self.client.post(
            "/api/payments/process/",
            {"order_number": order.order_number, "payment_status": "COMPLETED"},
            format="json",
        )
        self.assertEqual(repeated_confirmation.data["email_notification"], "not_needed")

        processing = self.client.patch(
            f"/api/orders/{order.order_number}/status/",
            {"status": "PROCESSING"},
            format="json",
        )
        self.assertEqual(processing.data["email_notification"], "sent")

        shipped = self.client.patch(
            f"/api/deliveries/{delivery.id}/update-status/",
            {"status": "IN_TRANSIT"},
            format="json",
        )
        self.assertEqual(shipped.data["email_notification"], "sent")

        delivered = self.client.patch(
            f"/api/deliveries/{delivery.id}/update-status/",
            {"status": "DELIVERED"},
            format="json",
        )
        self.assertEqual(delivered.data["email_notification"], "sent")

        customer_emails = [m for m in mail.outbox if "customer@example.com" in m.to]
        admin_emails = [m for m in mail.outbox if "extrauserdata@gmail.com" in m.to]
        self.assertEqual(len(customer_emails), 4)
        self.assertEqual(len(admin_emails), 4)
        for message in customer_emails:
            self.assertEqual(message.from_email, "extrauserdata@gmail.com")
            self.assertIn(order.order_number, message.subject)
        for message in admin_emails:
            self.assertIn("Admin Alert", message.subject)
            self.assertIn(order.order_number, message.subject)
        self.assertIn("Confirmed", customer_emails[0].subject)
        self.assertIn("Processing", customer_emails[1].subject)
        self.assertIn("Shipped", customer_emails[2].subject)
        self.assertIn("Delivered", customer_emails[3].subject)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend",
        EMAIL_HOST_USER="extrauserdata@gmail.com",
        EMAIL_HOST_PASSWORD="",
    )
    def test_console_backend_does_not_claim_customer_email_was_sent(self):
        order = Order.objects.create(
            total_amount=Decimal("10.00"),
            shipping_name="Mail Customer",
            shipping_email="customer@example.com",
            shipping_phone="9999999999",
            shipping_address="1 Main Street",
            shipping_city="Mumbai",
            shipping_state="Maharashtra",
            shipping_postal_code="400001",
            status=Order.Status.CONFIRMED,
        )

        self.assertEqual(
            send_order_status_notification(order, Order.Status.PENDING),
            "logged",
        )

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST_USER="extrauserdata@gmail.com",
        EMAIL_HOST_PASSWORD="",
    )
    def test_missing_smtp_password_reports_email_not_configured(self):
        order = Order.objects.create(
            total_amount=Decimal("10.00"),
            shipping_name="Mail Customer",
            shipping_email="customer@example.com",
            shipping_phone="9999999999",
            shipping_address="1 Main Street",
            shipping_city="Mumbai",
            shipping_state="Maharashtra",
            shipping_postal_code="400001",
            status=Order.Status.CONFIRMED,
        )

        self.assertEqual(
            send_order_status_notification(order, Order.Status.PENDING),
            "not_configured",
        )

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        DEFAULT_FROM_EMAIL="extrauserdata@gmail.com",
        EMAIL_HOST_USER="extrauserdata@gmail.com",
        EMAIL_HOST_PASSWORD="test-app-password",
    )
    def test_staff_can_resend_current_order_status_email(self):
        order = Order.objects.create(
            total_amount=Decimal("10.00"),
            shipping_name="Mail Customer",
            shipping_email="customer@example.com",
            shipping_phone="9999999999",
            shipping_address="1 Main Street",
            shipping_city="Mumbai",
            shipping_state="Maharashtra",
            shipping_postal_code="400001",
            status=Order.Status.CONFIRMED,
        )
        admin = User.objects.create_user(username="resend-manager", is_staff=True)
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(admin)}",
        )

        response = self.client.post(
            f"/api/orders/{order.order_number}/resend-status-email/",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email_notification"], "sent")
        # 1 sent to customer, 1 sent to admin
        self.assertEqual(len(mail.outbox), 2)
        customer_mail = [m for m in mail.outbox if "customer@example.com" in m.to][0]
        admin_mail = [m for m in mail.outbox if "extrauserdata@gmail.com" in m.to][0]
        self.assertIn("Confirmed", customer_mail.subject)
        self.assertIn("Admin Alert", admin_mail.subject)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        DEFAULT_FROM_EMAIL="extrauserdata@gmail.com",
        EMAIL_HOST_USER="extrauserdata@gmail.com",
        EMAIL_HOST_PASSWORD="test-app-password",
        ADMIN_EMAIL="extrauserdata@gmail.com",
    )
    def test_new_order_creation_sends_notification_to_admin_and_customer_with_items_and_payment(self):
        session_id = "test-session-email-notif"
        self.client.post(
            "/api/cart/add/",
            {"product_id": self.product.id, "quantity": 2, "session_id": session_id},
            format="json",
        )

        mail.outbox = []
        order_payload = {
            "session_id": session_id,
            "shipping_name": "John Buyer",
            "shipping_email": "buyer@example.com",
            "shipping_phone": "+91 9876543210",
            "shipping_address": "Flat 101, Solapur",
            "shipping_city": "Solapur",
            "shipping_state": "Maharashtra",
            "shipping_postal_code": "413001",
            "shipping_country": "India",
            "payment_method": "COD",
        }
        response = self.client.post("/api/orders/create/", order_payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["email_notification"], "sent")

        # Two emails must be sent: 1 to Admin, 1 to Customer
        self.assertEqual(len(mail.outbox), 2)
        admin_mail = mail.outbox[0]
        customer_mail = mail.outbox[1]

        self.assertEqual(admin_mail.to, ["extrauserdata@gmail.com"])
        self.assertIn("Admin Alert", admin_mail.subject)
        self.assertIn("Test Headphones", admin_mail.body)
        self.assertIn("Qty: 2", admin_mail.body)
        self.assertIn("199.98", admin_mail.body)
        self.assertIn("John Buyer", admin_mail.body)

        self.assertEqual(customer_mail.to, ["buyer@example.com"])
        self.assertIn("Order Confirmation", customer_mail.subject)
        self.assertIn("Test Headphones", customer_mail.body)
        self.assertIn("Qty: 2", customer_mail.body)
        self.assertIn("199.98", customer_mail.body)

    def test_category_crud_and_visibility_filtering(self):
        # Admin creates category
        admin = User.objects.create_user(username="category_admin", password="AdminPassword123!", is_staff=True)
        admin_token = create_jwt_token(admin)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {admin_token}")

        # 1. Create category
        create_res = self.client.post("/api/categories/", {
            "name": "Books & Stationery",
            "description": "Best books",
            "is_active": True,
        }, format="json")
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        cat_id = create_res.data["id"]
        self.assertTrue(create_res.data["is_active"])

        # Create a product under this category
        book_prod = Product.objects.create(
            category_id=cat_id,
            name="Django Guide",
            slug="django-guide",
            price=Decimal("49.99"),
            stock=5,
            is_active=True,
        )

        # 2. Edit category name and description
        edit_res = self.client.patch(f"/api/categories/{cat_id}/", {
            "name": "Books, Comics & Stationery",
            "description": "Books and comics",
        }, format="json")
        self.assertEqual(edit_res.status_code, status.HTTP_200_OK)
        self.assertEqual(edit_res.data["name"], "Books, Comics & Stationery")
        self.assertEqual(edit_res.data["description"], "Books and comics")

        # Public customer sees the category and product
        self.client.credentials()  # Clear auth (public user)
        public_cats = self.client.get("/api/categories/")
        cat_ids = [c["id"] for c in public_cats.data.get("results", public_cats.data)]
        self.assertIn(cat_id, cat_ids)

        public_prods = self.client.get("/api/products/")
        prod_ids = [p["id"] for p in public_prods.data.get("results", public_prods.data)]
        self.assertIn(book_prod.id, prod_ids)

        # 3. Set category is_active=False (hide category)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {admin_token}")
        hide_res = self.client.patch(f"/api/categories/{cat_id}/", {
            "is_active": False,
        }, format="json")
        self.assertEqual(hide_res.status_code, status.HTTP_200_OK)
        self.assertFalse(hide_res.data["is_active"])

        # 4. Verify public customer no longer sees the category or its products
        self.client.credentials()  # Clear auth (public user)
        public_cats = self.client.get("/api/categories/")
        cat_ids = [c["id"] for c in public_cats.data.get("results", public_cats.data)]
        self.assertNotIn(cat_id, cat_ids)

        public_prods = self.client.get("/api/products/")
        prod_ids = [p["id"] for p in public_prods.data.get("results", public_prods.data)]
        self.assertNotIn(book_prod.id, prod_ids)

        # Direct product detail for inactive category returns 404 to public
        detail_res = self.client.get(f"/api/products/{book_prod.id}/")
        self.assertEqual(detail_res.status_code, status.HTTP_404_NOT_FOUND)

        # Public cannot add product of inactive category to cart
        cart_res = self.client.post("/api/cart/add/", {
            "product_id": book_prod.id,
            "quantity": 1,
        }, format="json")
        self.assertEqual(cart_res.status_code, status.HTTP_404_NOT_FOUND)

        # Admin can still see inactive category and product
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {admin_token}")
        admin_cats = self.client.get("/api/categories/")
        admin_cat_ids = [c["id"] for c in admin_cats.data.get("results", admin_cats.data)]
        self.assertIn(cat_id, admin_cat_ids)

        admin_prods = self.client.get("/api/products/")
        admin_prod_ids = [p["id"] for p in admin_prods.data.get("results", admin_prods.data)]
        self.assertIn(book_prod.id, admin_prod_ids)

        # 5. Delete category
        del_res = self.client.delete(f"/api/categories/{cat_id}/")
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Category.objects.filter(id=cat_id).exists())

        # Product still exists as uncategorized (on_delete=SET_NULL)
        book_prod.refresh_from_db()
        self.assertIsNone(book_prod.category)


class StorefrontContentTestCase(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user("manager", password="x", is_staff=True)
        self.customer = User.objects.create_user("buyer", password="x")
        self.sale = Product.objects.create(name="Camera", price=80, original_price=100, stock=2)
        self.plain = Product.objects.create(name="Cable", price=10, stock=5)

    def as_user(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {create_jwt_token(user)}")

    def test_hero_slide_crud_is_staff_only(self):
        payload = {"title": "New", "image_url": "/hero/laptop.jpg"}
        for user in (None, self.customer):
            if user:
                self.as_user(user)
            self.assertEqual(self.client.post("/api/hero-slides/", payload).status_code, 403)

        self.as_user(self.staff)
        created = self.client.post("/api/hero-slides/", payload)
        self.assertEqual(created.status_code, 201, created.data)
        url = f"/api/hero-slides/{created.data['id']}/"
        self.assertEqual(self.client.patch(url, {"button_link": "javascript:alert(1)"}).status_code, 400)
        self.assertEqual(self.client.patch(url, {"image_url": "ftp://x"}).status_code, 400)
        self.assertEqual(self.client.patch(url, {"is_active": False}).status_code, 200)
        self.assertEqual(len(self.client.get("/api/hero-slides/").data), 1)
        self.assertEqual(len(self.client.get("/api/hero-slides/?visible=true").data), 0)
        self.client.credentials()
        self.assertEqual(len(self.client.get("/api/hero-slides/").data), 0)
        self.as_user(self.staff)
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_advertisement_shows_only_buyable_products(self):
        self.as_user(self.customer)
        payload = {"title": "Deal", "product": self.sale.id}
        self.assertEqual(self.client.post("/api/advertisements/", payload, format="json").status_code, 403)
        self.as_user(self.staff)
        self.assertEqual(self.client.post("/api/advertisements/", payload, format="json").status_code, 201)
        self.client.credentials()
        ads = self.client.get("/api/advertisements/").data
        self.assertEqual(ads[0]["product_detail"]["discount_percentage"], 20)
        Product.objects.filter(pk=self.sale.pk).update(stock=0)
        self.assertEqual(self.client.get("/api/advertisements/").data, [])

    def test_advertisement_placements_are_separate(self):
        self.as_user(self.staff)
        for title, extra in (("Side", {}), ("Pop", {"placement": "popup"})):
            payload = {"title": title, "product": self.sale.id, **extra}
            self.assertEqual(self.client.post("/api/advertisements/", payload, format="json").status_code, 201)
        payload["placement"] = "footer"
        self.assertEqual(self.client.post("/api/advertisements/", payload, format="json").status_code, 400)
        for placement, title in (("sidebar", "Side"), ("popup", "Pop")):
            ads = self.client.get(f"/api/advertisements/?placement={placement}").data
            self.assertEqual([ad["title"] for ad in ads], [title])

    def test_product_sale_filter_and_ordering(self):
        def names(query):
            return [item["name"] for item in self.client.get(f"/api/products/?{query}").data["results"]]
        self.assertEqual(names("on_sale=true"), ["Camera"])
        self.assertEqual(names("min_discount=20"), ["Camera"])
        self.assertEqual(names("min_discount=21"), [])
        self.assertEqual(len(names("min_discount=abc")), 2)
        self.assertEqual(names("ordering=price_low"), ["Cable", "Camera"])
        self.assertEqual(names("ordering=price_high"), ["Camera", "Cable"])
        self.assertEqual(names("ordering=discount"), ["Camera", "Cable"])

    def test_search_matches_words_in_any_order_and_category(self):
        audio = Category.objects.create(name="Audio")
        Product.objects.create(name="Wireless Studio Headphones", category=audio, price=50, stock=1)

        def names(search):
            response = self.client.get("/api/products/", {"search": search})
            return [item["name"] for item in response.data["results"]]
        self.assertEqual(names("headphones wireless"), ["Wireless Studio Headphones"])
        self.assertEqual(names("audio"), ["Wireless Studio Headphones"])
        self.assertEqual(names("wireless camera"), [])

    def test_search_understands_a_price_limit(self):
        for name, price in (("Office Laptop", 34000), ("Gaming Laptop", 72000)):
            Product.objects.create(name=name, price=price, stock=1)

        def names(search):
            response = self.client.get("/api/products/", {"search": search, "ordering": "price_low"})
            return [item["name"] for item in response.data["results"]]
        for search in ("laptop under 50000", "laptop under 50k", "laptop below ₹50,000"):
            self.assertEqual(names(search), ["Office Laptop"], search)
        self.assertEqual(names("laptop under"), ["Office Laptop", "Gaming Laptop"])
        self.assertEqual(names("under 50"), ["Cable"])

    def test_suggestions_lead_to_results(self):
        laptops = Category.objects.create(name="Computers")
        for name, price in (("Office Laptop", 34000), ("Gaming Laptop", 72000), ("Laptop Stand Metal", 900)):
            Product.objects.create(name=name, price=price, stock=1, category=laptops)

        def suggest(search):
            return self.client.get("/api/products/suggestions/", {"search": search}).data
        texts = [item["text"] for item in suggest("lap")]
        self.assertEqual(texts[0], "laptop")
        self.assertIn("laptop under 34000", texts)
        self.assertIn("laptop in Computers", texts)
        self.assertIn("laptop stand metal", texts)
        Product.objects.create(name="Eco Lamp", price=20, stock=1, description="a lap light")
        for item in [entry for typed in ("lap", "", "e", "l", "gaming l", "o") for entry in suggest(typed)]:
            found = self.client.get("/api/products/", {"search": item["search"], "category": item["category"] or ""})
            self.assertGreater(found.data["count"], 0, item)
        self.assertNotIn("laptop", [item["text"] for item in suggest("laptop")])
        self.assertEqual(suggest("nothing here"), [])

    def test_product_detail_has_brand_and_specifications(self):
        self.as_user(self.staff)
        url = f"/api/products/{self.sale.id}/"
        saved = self.client.patch(url, {"brand": "Acme", "specifications": "Sensor: 24 MP"}, format="json")
        self.assertEqual(saved.status_code, 200)
        self.client.credentials()
        detail = self.client.get(url).data
        self.assertEqual((detail["brand"], detail["specifications"]), ("Acme", "Sensor: 24 MP"))
        self.assertEqual(self.client.get("/api/products/?search=acme").data["count"], 1)
        products = [item["product"] for item in self.client.get("/api/products/suggestions/?search=cam").data if "product" in item]
        self.assertEqual(products, [self.sale.id])

        Product.objects.filter(pk=self.sale.pk).update(is_active=False)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_product_photos(self):
        url = f"/api/products/{self.sale.id}/"
        photo = {"image_url": "https://example.com/back.jpg"}
        self.as_user(self.customer)
        self.assertEqual(self.client.post(f"{url}images/", photo).status_code, 403)

        self.as_user(self.staff)
        Product.objects.filter(pk=self.sale.pk).update(image_url="https://example.com/front.jpg")
        self.assertEqual(self.client.post(f"{url}images/", {"image_url": "javascript:x"}).status_code, 400)
        photo_id = self.client.post(f"{url}images/", photo).data["id"]
        other_url = f"/api/products/{self.plain.id}/images/{photo_id}/"
        self.assertEqual(self.client.delete(other_url).status_code, 404)

        swapped = self.client.post(f"{url}images/{photo_id}/make-main/").data
        self.assertEqual(swapped["image_url"], "https://example.com/back.jpg")
        self.assertEqual(swapped["images"][0]["image_url"], "https://example.com/front.jpg")
        for _ in range(7):
            self.assertEqual(self.client.post(f"{url}images/", photo).status_code, 201)
        self.assertEqual(self.client.post(f"{url}images/", photo).status_code, 400)
        self.assertEqual(self.client.delete(f"{url}images/{photo_id}/").status_code, 204)

        self.client.credentials()
        self.assertEqual(len(self.client.get(url).data["images"]), 7)
        self.assertNotIn("images", self.client.get("/api/products/").data["results"][0])
        self.assertEqual(self.client.delete(f"{url}images/{photo_id}/").status_code, 403)

    def test_price_range(self):
        for price in (295, 47316, 74800, 130400):
            Product.objects.create(name=f"P{price}", price=price, stock=1)
        Product.objects.create(name="Hidden", price=999999, stock=1, is_active=False)
        data = self.client.get("/api/products/price_range/").data
        self.assertEqual((data["min"], data["max"]), (Decimal("10"), Decimal("130400")))
        self.assertEqual(data["breaks"], [80, 300, 47000, 75000])
        empty = self.client.get("/api/products/price_range/?search=nothing").data
        self.assertEqual(empty, {"min": None, "max": None, "breaks": []})


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PasswordResetSecurityTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client = APIClient()
        self.user = User.objects.create_user("owner", "owner@example.com", "OriginalPassword123!")

    def request_link(self):
        self.client.post("/api/auth/password-reset/", {"email": self.user.email}, format="json")
        line = next(x for x in mail.outbox[-1].body.splitlines() if x.startswith("http"))
        return {key: value[0] for key, value in parse_qs(urlparse(line).query).items()}

    def confirm(self, **data):
        return self.client.post("/api/auth/password-reset/confirm/", data, format="json")

    def test_email_and_password_alone_cannot_change_a_password(self):
        data = {"email": self.user.email, "new_password": "Attacker847!", "confirm_password": "Attacker847!"}
        old = self.client.post("/api/auth/forgot-password/", data, format="json")
        self.assertEqual(old.status_code, 404)
        self.client.post("/api/auth/password-reset/", data, format="json")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OriginalPassword123!"))

    def test_bad_links_and_weak_passwords_are_rejected(self):
        link = self.request_link()
        other = User.objects.create_user("other", "other@example.com", "OriginalPassword123!")
        for uid in ("", "%%%", "_____w", "bm90LWEtbnVtYmVy"):
            self.assertEqual(self.confirm(uid=uid, token=link["token"], new_password="Strong847!x").status_code, 400)
        other_uid = urlsafe_base64_encode(force_bytes(other.pk))
        self.assertEqual(self.confirm(uid=other_uid, token=link["token"], new_password="Strong847!x").status_code, 400)
        self.assertEqual(self.confirm(**link, new_password="12345678").status_code, 400)
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            self.assertEqual(self.confirm(**link, new_password="Strong847!x").status_code, 400)
        self.assertEqual(self.confirm(**link, new_password="Strong847!x").status_code, 200)

    def test_requests_for_one_inbox_are_limited(self):
        codes = [
            self.client.post("/api/auth/password-reset/", {"email": self.user.email}, format="json").status_code
            for _ in range(6)
        ]
        self.assertEqual(codes, [200] * 5 + [429])
        self.assertEqual(len(mail.outbox), 5)
