import os, datetime as dt, json, hmac, time
from decimal import Decimal
from typing import Optional
from fastapi import FastAPI, APIRouter, Depends, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, String, ForeignKey, Numeric, Date, Boolean, Text, DateTime, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker, Session

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg2://khata:khata@localhost:5432/khata")
_engine_kwargs = {"pool_pre_ping": True}
if DATABASE_URL.startswith(("postgresql", "postgres://")):
    _engine_kwargs.update(
        pool_recycle=300,
        pool_size=5,
        max_overflow=5,
        connect_args={"connect_timeout": 10},
    )
engine = create_engine(DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(engine, expire_on_commit=False)

class Base(DeclarativeBase): pass
class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120)); brand: Mapped[str] = mapped_column(String(80), default="")
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    unit: Mapped[str] = mapped_column(String(30), default="piece")
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2)); active: Mapped[bool] = mapped_column(Boolean, default=True)
    image_data: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    category: Mapped[Optional[Category]] = relationship(lazy="joined")
class Purchase(Base):
    __tablename__ = "purchases"
    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[dt.date] = mapped_column(Date, index=True); note: Mapped[str] = mapped_column(String, default="")
    items: Mapped[list["Item"]] = relationship(cascade="all, delete-orphan", lazy="selectin", order_by="Item.id")
class Item(Base):
    __tablename__ = "purchase_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    product_name: Mapped[str] = mapped_column(String(160)); category_name: Mapped[str] = mapped_column(String(60), default="")
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 2)); unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2))
class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True, index=True)
    p256dh: Mapped[str] = mapped_column(Text)
    auth: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)

def db():
    with SessionLocal() as s: yield s

class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=120); brand: str = ""; category_id: Optional[int] = None
    unit: str = "piece"; price: Decimal = Field(ge=0); active: bool = True
    image_data: Optional[str] = None
class ItemIn(BaseModel):
    product_id: int; quantity: Decimal = Field(gt=0); unit_price: Optional[Decimal] = Field(default=None, ge=0)
class PurchaseIn(BaseModel):
    date: dt.date; note: str = ""; items: list[ItemIn] = Field(min_length=1)
class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
class PushKeys(BaseModel):
    endpoint: str = Field(min_length=20)
    keys: dict[str, str]

def pj(p: Product): return dict(id=p.id, name=p.name, brand=p.brand, category_id=p.category_id,
    category=p.category.name if p.category else "", unit=p.unit, price=float(p.price), active=p.active, image_data=p.image_data)
def uj(p: Purchase): return dict(id=p.id, date=p.date.isoformat(), note=p.note, total=float(sum(i.subtotal for i in p.items)),
    items=[dict(id=i.id, product_id=i.product_id, name=i.product_name, category=i.category_name,
                quantity=float(i.quantity), unit_price=float(i.unit_price), subtotal=float(i.subtotal)) for i in p.items])

app = FastAPI(title="Daily Khata")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
                   allow_methods=["*"], allow_headers=["*"])
r = APIRouter(prefix="/api")

@app.on_event("startup")
def startup():
    last_exc = None
    for attempt in range(3):
        try:
            Base.metadata.create_all(engine)
            with SessionLocal() as s:
                if s.scalar(select(Category.id).limit(1)) is None:
                    cats = {n: Category(name=n) for n in ["Milk", "Dairy", "Bakery", "Grocery"]}
                    s.add_all(cats.values()); s.flush()
                    s.add_all([Product(name="Amul Gold Milk 500 ml", brand="Amul", category_id=cats["Milk"].id, unit="pouch", price=Decimal(37)),
                        Product(name="Amul Masti Dahi ₹25", brand="Amul", category_id=cats["Dairy"].id, unit="pack", price=Decimal(25)),
                        Product(name="Amul Masti Dahi ₹10", brand="Amul", category_id=cats["Dairy"].id, unit="pack", price=Decimal(10)),
                        Product(name="Toast", brand="", category_id=cats["Bakery"].id, unit="packet", price=Decimal(30))])
                    s.commit()
            return
        except OperationalError as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(attempt + 1)
    if last_exc is not None:
        raise last_exc

@r.get("/health")
def health(s: Session = Depends(db)):
    try:
        s.execute(select(1))
        return {"ok": True}
    except OperationalError:
        raise HTTPException(503, "Database is waking up. Please try again.")

@r.get("/categories")
def cats(s: Session = Depends(db)): return [dict(id=c.id, name=c.name) for c in s.scalars(select(Category).order_by(Category.name))]
@r.post("/categories")
def add_cat(b: CategoryIn, s: Session = Depends(db)):
    if s.scalar(select(Category).where(Category.name == b.name)): raise HTTPException(409, "Category already exists")
    c = Category(name=b.name); s.add(c); s.commit(); return dict(id=c.id, name=c.name)
@r.delete("/categories/{cid}")
def del_cat(cid: int, s: Session = Depends(db)):
    c = s.get(Category, cid)
    if not c: raise HTTPException(404, "Not found")
    s.delete(c); s.commit(); return {"ok": True}

@r.get("/products")
def products(s: Session = Depends(db)): return [pj(p) for p in s.scalars(select(Product).order_by(Product.name))]
@r.post("/products")
def add_product(b: ProductIn, s: Session = Depends(db)):
    p = Product(**b.model_dump()); s.add(p); s.commit(); s.refresh(p); return pj(p)
@r.put("/products/{pid}")
def edit_product(pid: int, b: ProductIn, s: Session = Depends(db)):
    p = s.get(Product, pid)
    if not p: raise HTTPException(404, "Not found")
    for k, v in b.model_dump().items(): setattr(p, k, v)
    s.commit(); s.refresh(p); return pj(p)
@r.delete("/products/{pid}")
def del_product(pid: int, s: Session = Depends(db)):
    p = s.get(Product, pid)
    if not p: raise HTTPException(404, "Not found")
    s.delete(p); s.commit(); return {"ok": True}

def fill(p: Purchase, b: PurchaseIn, s: Session):
    p.date, p.note = b.date, b.note; p.items.clear()
    product_ids = list({it.product_id for it in b.items})
    products_by_id = {pr.id: pr for pr in s.scalars(select(Product).where(Product.id.in_(product_ids)))}
    for it in b.items:
        pr = products_by_id.get(it.product_id)
        if not pr: raise HTTPException(400, f"Unknown product {it.product_id}")
        price = it.unit_price if it.unit_price is not None else pr.price
        p.items.append(Item(product_id=pr.id, product_name=pr.name, category_name=pr.category.name if pr.category else "",
                            quantity=it.quantity, unit_price=price, subtotal=(it.quantity * price).quantize(Decimal("0.01"))))

@r.post("/purchases")
def add_purchase(b: PurchaseIn, s: Session = Depends(db)):
    p = Purchase(); fill(p, b, s); s.add(p); s.commit(); return uj(p)
@r.put("/purchases/{pid}")
def edit_purchase(pid: int, b: PurchaseIn, s: Session = Depends(db)):
    p = s.get(Purchase, pid)
    if not p: raise HTTPException(404, "Not found")
    fill(p, b, s); s.commit(); return uj(p)
@r.delete("/purchases/{pid}")
def del_purchase(pid: int, s: Session = Depends(db)):
    p = s.get(Purchase, pid)
    if not p: raise HTTPException(404, "Not found")
    s.delete(p); s.commit(); return {"ok": True}
@r.get("/purchases")
def purchases(start: Optional[dt.date] = None, end: Optional[dt.date] = None, product: Optional[str] = None,
              category: Optional[str] = None, s: Session = Depends(db)):
    if start and end and start > end:
        raise HTTPException(400, "Start date is after end date")
    q = select(Purchase).order_by(Purchase.date.desc(), Purchase.id.desc())
    if start: q = q.where(Purchase.date >= start)
    if end: q = q.where(Purchase.date <= end)
    out = [uj(p) for p in s.scalars(q)]
    if product: out = [p for p in out if any(product.lower() in i["name"].lower() for i in p["items"])]
    if category: out = [p for p in out if any(i["category"] == category for i in p["items"])]
    return out

def _summarize_rows(ps: list[Purchase], start: Optional[dt.date], end: Optional[dt.date]):
    zero = Decimal("0")
    by_day, by_prod, by_cat = {}, {}, {}
    milk = zero

    for p in ps:
        for i in p.items:
            sub = i.subtotal
            qty = i.quantity
            day_key = p.date.isoformat()
            category = i.category_name or "Uncategorised"

            by_day[day_key] = by_day.get(day_key, zero) + sub

            product = by_prod.setdefault(
                i.product_name,
                {"name": i.product_name, "quantity": zero, "total": zero}
            )
            product["quantity"] += qty
            product["total"] += sub

            by_cat[category] = by_cat.get(category, zero) + sub

            if i.category_name == "Milk":
                milk += qty

    total = sum(by_day.values(), zero)
    lo = start or min((p.date for p in ps), default=dt.date.today())
    hi = end or max((p.date for p in ps), default=dt.date.today())
    days = max((hi - lo).days + 1, 1)

    top = max(by_day.items(), key=lambda x: x[1], default=None)

    def money(value):
        return float(value.quantize(Decimal("0.01")))

    return dict(
        total=money(total),
        entries=len(ps),
        milk_quantity=float(milk),
        days=days,
        average_daily=money(total / Decimal(days)),
        highest_day={
            "date": top[0],
            "total": money(top[1])
        } if top else None,
        products=[
            {
                "name": item["name"],
                "quantity": float(item["quantity"]),
                "total": money(item["total"])
            }
            for item in sorted(
                by_prod.values(),
                key=lambda x: -x["total"]
            )
        ],
        categories=[
            {"name": name, "total": money(value)}
            for name, value in sorted(
                by_cat.items(),
                key=lambda x: -x[1]
            )
        ],
        daily=[
            {"date": name, "total": money(value)}
            for name, value in sorted(by_day.items())
        ]
    )

def summarize(s: Session, start: Optional[dt.date], end: Optional[dt.date]):
    q = select(Purchase)
    if start:
        q = q.where(Purchase.date >= start)
    if end:
        q = q.where(Purchase.date <= end)
    return _summarize_rows(list(s.scalars(q)), start, end)

@r.get("/summary")
def summary(start: Optional[dt.date] = None, end: Optional[dt.date] = None, s: Session = Depends(db)):
    if start and end and start > end: raise HTTPException(400, "Start date is after end date")
    return summarize(s, start, end)

@r.get("/dashboard")
def dashboard(today: Optional[dt.date] = None, s: Session = Depends(db)):
    t = today or dt.date.today()
    month_start = t.replace(day=1)
    week_start = t - dt.timedelta(days=6)
    range_start = min(month_start, week_start)
    rows = list(s.scalars(select(Purchase).where(Purchase.date >= range_start, Purchase.date <= t)))
    month_rows = [p for p in rows if p.date >= month_start]
    week_rows = [p for p in rows if p.date >= week_start]
    today_rows = [p for p in rows if p.date == t]
    m = _summarize_rows(month_rows, month_start, t)
    wd = {d["date"]: d["total"] for d in _summarize_rows(week_rows, week_start, t)["daily"]}
    ds = [(t - dt.timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    recent = [uj(p) for p in s.scalars(select(Purchase).order_by(Purchase.date.desc(), Purchase.id.desc()).limit(5))]
    return dict(today_total=_summarize_rows(today_rows, t, t)["total"], month=m, last7=[dict(date=d, total=wd.get(d, 0)) for d in ds], recent=recent)

# Web Push: one subscription is stored for each browser/device that opts in.
@r.get("/push/public-key")
def push_public_key():
    key = os.getenv("VAPID_PUBLIC_KEY", "")
    if not key: raise HTTPException(503, "Push notifications are not configured yet")
    return {"publicKey": key}

@r.post("/push/subscribe")
def push_subscribe(b: PushKeys, s: Session = Depends(db)):
    if not b.keys.get("p256dh") or not b.keys.get("auth"):
        raise HTTPException(400, "Invalid push subscription keys")
    sub = s.scalar(select(PushSubscription).where(PushSubscription.endpoint == b.endpoint))
    if sub is None:
        s.add(PushSubscription(endpoint=b.endpoint, p256dh=b.keys["p256dh"], auth=b.keys["auth"]))
    else:
        sub.p256dh, sub.auth = b.keys["p256dh"], b.keys["auth"]
    s.commit()
    return {"ok": True}

@r.delete("/push/subscribe")
def push_unsubscribe(b: PushKeys, s: Session = Depends(db)):
    sub = s.scalar(select(PushSubscription).where(PushSubscription.endpoint == b.endpoint))
    if sub:
        s.delete(sub); s.commit()
    return {"ok": True}

@r.post("/internal/send-daily-reminder")
def send_daily_reminder(authorization: Optional[str] = Header(default=None), s: Session = Depends(db)):
    expected = os.getenv("DAILY_REMINDER_TOKEN", "")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "Unauthorized")
    private_key = os.getenv("VAPID_PRIVATE_KEY", "")
    if not os.getenv("VAPID_PUBLIC_KEY") or not private_key:
        raise HTTPException(503, "VAPID keys are not configured")
    from pywebpush import webpush, WebPushException
    payload = json.dumps({"title":"Qureshi's House","body":"Aaj ki purchases add karna mat bhoolna! ❤️","url":"/","tag":"daily-purchase-reminder"}, ensure_ascii=False)
    subscriptions = list(s.scalars(select(PushSubscription)))
    sent = removed = failed = 0
    for sub in subscriptions:
        try:
            webpush(subscription_info={"endpoint":sub.endpoint,"keys":{"p256dh":sub.p256dh,"auth":sub.auth}},
                    data=payload, vapid_private_key=private_key,
                    vapid_claims={"sub":os.getenv("VAPID_SUBJECT","mailto:tltechnologics@gmail.com")}, ttl=3600)
            sent += 1
        except WebPushException as exc:
            status = getattr(getattr(exc,"response",None),"status_code",None)
            if status in (404,410): s.delete(sub); removed += 1
            else: failed += 1
        except Exception: failed += 1
    s.commit()
    return {"ok":True,"sent":sent,"removed_expired":removed,"failed":failed}

app.include_router(r)
