import hmac
import os
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (Flask, abort, flash, redirect, render_template, request,
                   session, url_for)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFError, CSRFProtect
from sqlalchemy import func, or_, text, update
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.middleware.proxy_fix import ProxyFix

MAX_QTY = 1_000_000


def required(name):
    value = os.environ.get(name, "")
    if not value or value.startswith("CHANGE_ME"):
        raise RuntimeError(f"Set a real value for environment variable: {name}")
    return value


def database_url():
    """MySQL when DB_HOST is set, otherwise a SQLite file."""
    if os.environ.get("DB_HOST"):
        return URL.create(
            "mysql+pymysql",
            username=required("DB_USERNAME"),
            password=required("DB_PASSWORD"),
            host=os.environ["DB_HOST"],
            port=int(os.environ.get("DB_PORT", "3306")),
            database=required("DB_DATABASE"),
            query={"charset": "utf8mb4"},
        )
    return "sqlite:///" + os.environ.get("SQLITE_PATH", "/data/stock.db")


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config.update(
    SECRET_KEY=required("SECRET_KEY"),
    SQLALCHEMY_DATABASE_URI=database_url(),
    SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "true").lower() == "true",
    MAX_CONTENT_LENGTH=64 * 1024,
)
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = required("ADMIN_PASSWORD")
TIMEZONE = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Phnom_Penh"))

db = SQLAlchemy(app)
CSRFProtect(app)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Product(db.Model):
    __tablename__ = "products"
    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(50), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    price = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    quantity = db.Column(db.Integer, nullable=False, default=0)
    low_stock = db.Column(db.Integer, nullable=False, default=5)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    movements = db.relationship("Movement", back_populates="product",
                                cascade="all, delete-orphan")


class Movement(db.Model):
    __tablename__ = "movements"
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.ForeignKey("products.id"), nullable=False, index=True)
    change = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(200), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    product = db.relationship("Product", back_populates="movements")


def init_db(attempts=15):
    """Create tables, waiting for a database container that is still starting."""
    with app.app_context():
        for attempt in range(1, attempts + 1):
            try:
                db.create_all()
                break
            except OperationalError as error:
                if attempt == attempts:
                    raise
                print(f"Database not ready ({attempt}/{attempts}): {error.orig}", flush=True)
                time.sleep(2)
        # Gunicorn forks after this; workers must open their own connections.
        db.engine.dispose()


init_db()


@app.template_filter("localtime")
def localtime(value):
    return value.replace(tzinfo=timezone.utc).astimezone(TIMEZONE).strftime("%Y-%m-%d %H:%M")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def whole_number(field, label, minimum=0):
    try:
        value = int(request.form.get(field, "").strip())
    except ValueError:
        raise ValueError(f"{label} must be a whole number.")
    if not minimum <= value <= MAX_QTY:
        raise ValueError(f"{label} must be between {minimum} and {MAX_QTY:,}.")
    return value


def read_product_form():
    sku = request.form.get("sku", "").strip()
    name = request.form.get("name", "").strip()
    if not sku or len(sku) > 50:
        raise ValueError("SKU is required (50 characters at most).")
    if not name or len(name) > 150:
        raise ValueError("Name is required (150 characters at most).")
    try:
        price = Decimal(request.form.get("price", "").strip())
        if not price.is_finite() or not 0 <= price < 100_000_000:
            raise InvalidOperation
    except InvalidOperation:
        raise ValueError("Price must be a positive number.")
    return {"sku": sku, "name": name, "price": price.quantize(Decimal("0.01")),
            "low_stock": whole_number("low_stock", "Low stock alert")}


@app.get("/healthz")
def healthz():
    db.session.execute(text("SELECT 1"))
    return {"status": "ok", "database": db.engine.dialect.name}


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user_ok = hmac.compare_digest(request.form.get("username", "").encode(), ADMIN_USERNAME.encode())
        pass_ok = hmac.compare_digest(request.form.get("password", "").encode(), ADMIN_PASSWORD.encode())
        if user_ok and pass_ok:
            session.clear()
            session["admin"] = True
            return redirect(url_for("index"))
        flash("Wrong username or password.", "error")
        return render_template("login.html"), 401
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
@login_required
def index():
    search = request.args.get("q", "").strip()
    low_only = request.args.get("low") == "1"
    query = db.select(Product).order_by(Product.name)
    if search:
        query = query.where(or_(Product.name.icontains(search, autoescape=True),
                                Product.sku.icontains(search, autoescape=True)))
    if low_only:
        query = query.where(Product.quantity <= Product.low_stock)
    products = db.paginate(query, per_page=25, error_out=False)
    totals = db.session.execute(db.select(
        func.count(Product.id),
        func.coalesce(func.sum(Product.quantity), 0),
        func.coalesce(func.sum(Product.quantity * Product.price), 0))).one()
    low_count = db.session.scalar(db.select(func.count(Product.id))
                                  .where(Product.quantity <= Product.low_stock))
    return render_template("index.html", products=products, search=search,
                           low_only=low_only, totals=totals, low_count=low_count)


@app.route("/products/new", methods=["GET", "POST"])
@login_required
def product_new():
    if request.method == "POST":
        try:
            product = Product(**read_product_form(),
                              quantity=whole_number("quantity", "Opening quantity"))
            if product.quantity:
                product.movements.append(Movement(change=product.quantity, note="Opening stock"))
            db.session.add(product)
            db.session.commit()
            flash(f"{product.name} added.", "success")
            return redirect(url_for("index"))
        except ValueError as error:
            flash(str(error), "error")
        except IntegrityError:
            db.session.rollback()
            flash("That SKU is already used.", "error")
        return render_template("form.html", product=None), 400
    return render_template("form.html", product=None)


@app.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
@login_required
def product_edit(product_id):
    product = db.get_or_404(Product, product_id)
    if request.method == "POST":
        try:
            for key, value in read_product_form().items():
                setattr(product, key, value)
            db.session.commit()
            flash(f"{product.name} saved.", "success")
            return redirect(url_for("index"))
        except ValueError as error:
            flash(str(error), "error")
        except IntegrityError:
            db.session.rollback()
            flash("That SKU is already used.", "error")
        return render_template("form.html", product=product), 400
    return render_template("form.html", product=product)


@app.post("/products/<int:product_id>/delete")
@login_required
def product_delete(product_id):
    product = db.get_or_404(Product, product_id)
    name = product.name
    db.session.delete(product)
    db.session.commit()
    flash(f"{name} deleted.", "success")
    return redirect(url_for("index"))


@app.route("/products/<int:product_id>/stock", methods=["GET", "POST"])
@login_required
def stock(product_id):
    product = db.get_or_404(Product, product_id)
    if request.method == "POST":
        try:
            direction = request.form.get("direction")
            if direction not in ("in", "out"):
                abort(400)
            amount = whole_number("amount", "Quantity", minimum=1)
            change = amount if direction == "in" else -amount
            # One conditional UPDATE, so simultaneous requests can't go below zero.
            result = db.session.execute(
                update(Product)
                .where(Product.id == product_id,
                       Product.quantity + change >= 0,
                       Product.quantity + change <= 2_000_000_000)
                .values(quantity=Product.quantity + change)
                .execution_options(synchronize_session=False))
            if result.rowcount != 1:
                db.session.rollback()
                raise ValueError("Not enough stock for that." if change < 0 else "Quantity is too large.")
            db.session.add(Movement(product_id=product_id, change=change,
                                    note=request.form.get("note", "").strip()[:200]))
            db.session.commit()
            flash("Stock updated.", "success")
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("stock", product_id=product_id))
    movements = db.session.scalars(
        db.select(Movement).where(Movement.product_id == product_id)
        .order_by(Movement.id.desc()).limit(100)).all()
    return render_template("stock.html", product=product, movements=movements)


@app.errorhandler(CSRFError)
def csrf_error(error):
    flash("Your session expired. Please try again.", "error")
    return redirect(url_for("login"))
