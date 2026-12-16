import hashlib
from datetime import datetime, timedelta, timezone
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from haatly.catalog.public import CATEGORY_NAMES, COLOUR_SWATCHES, FABRICS

HERE = Path(__file__).resolve().parent.parent
TEMPLATES = HERE / "templates"
RAZORPAY = "https://checkout.razorpay.com"
BASE_POLICY = (
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "manifest-src 'self'",
    "worker-src 'self'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "object-src 'none'",
)
PAY_POLICY = (
    "default-src 'self'",
    f"script-src 'self' {RAZORPAY}",
    f"frame-src {RAZORPAY} https://api.razorpay.com",
    f"connect-src 'self' {RAZORPAY} https://api.razorpay.com https://lumberjack.razorpay.com",
    "style-src 'self'",
    "img-src 'self' data: https:",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "object-src 'none'",
)
FLASHES = {
    "added_to_cart": "Added to your bag.",
    "removed": "Removed.",
    "saved": "Saved.",
    "wishlisted": "Saved to your wishlist.",
    "unwishlisted": "Removed from your wishlist.",
    "signed_out": "You are signed out.",
    "signed_in": "Welcome back.",
    "check_email": "Check your email for a link to continue.",
    "password_changed": "Your password is changed.",
    "requested": "Your request was sent to the store.",
    "joined": "You are now a member of this store.",
    "order_cancelled": "The order is cancelled.",
    "return_requested": "Your return request was sent to the store.",
    "store_created": "Your store is open. Add your details and products, then publish it.",
    "store_created_pending": "Your store is created. An administrator will approve it soon.",
    "email_verified": "Your email is confirmed and you are signed in.",
    "pin_saved": "PIN code saved. Showing stores around you.",
    "pin_unknown": "PIN code saved, but we do not know where it is, so distances are not shown.",
    "pin_invalid": "Enter a 6-digit PIN code that does not start with 0, like 560001.",
    "done": "Done.",
    "bulk_placed": "Maal parchi sent. The store will accept it or send a quote.",
    "request_sent": "Your request was sent. The store will answer here and in your notifications.",
    "visit_requested": "Visit requested. The store will confirm it.",
    "pickup_placed": "Order placed. We will tell you when it is ready; pay when you collect.",
    "uploaded": "Image uploaded.",
    "review_saved": "Your review is in the book.",
    "review_deleted": "Your review is deleted.",
    "review_reported": "Report sent. An administrator will look at it.",
    "review_not_reported": "The report could not be sent. Write a short reason and try again.",
    "reply_saved": "Your reply is public now.",
    "review_hidden": "The review is hidden.",
    "review_restored": "The review is shown again.",
    "review_kept": "The reports are closed and the review stays.",
}
STAMPS = {
    "added_to_cart": ("Added", "stamp-leaf"),
    "saved": ("Saved", "stamp-leaf"),
    "wishlisted": ("Saved", "stamp-leaf"),
    "requested": ("Requested", "stamp-ink"),
    "joined": ("Joined", "stamp-leaf"),
    "password_changed": ("Changed", "stamp-leaf"),
    "order_cancelled": ("Cancelled", "stamp-muted"),
    "store_created": ("Opened", "stamp-gold"),
    "email_verified": ("Verified", "stamp-leaf"),
    "pin_saved": ("Saved", "stamp-leaf"),
    "done": ("Done", "stamp-leaf"),
    "bulk_placed": ("Sent", "stamp-ink"),
    "request_sent": ("Sent", "stamp-ink"),
    "visit_requested": ("Booked", "stamp-ink"),
    "uploaded": ("Saved", "stamp-leaf"),
    "review_saved": ("Written", "stamp-ink"),
    "review_deleted": ("Deleted", "stamp-muted"),
    "review_reported": ("Reported", "stamp-ink"),
    "reply_saved": ("Replied", "stamp-ink"),
    "review_hidden": ("Hidden", "stamp-muted"),
    "review_restored": ("Restored", "stamp-leaf"),
    "review_kept": ("Kept", "stamp-leaf"),
}
FLASH_COOKIE = "haatly_flash"
PIN_COOKIE = "haatly_pin"
ONE_YEAR = 365 * 24 * 3600


def rupees(paise: int | None) -> str:
    if paise is None:
        return ""
    whole, part = divmod(int(paise), 100)
    digits = str(whole)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join([*groups, tail])
    return f"₹{digits}" if part == 0 else f"₹{digits}.{part:02d}"


def day(value: str | datetime | None) -> str:
    if value is None:
        return ""
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    return moment.strftime("%d %b %Y")


INDIA = timezone(timedelta(hours=5, minutes=30))


def when(value: str | datetime | None) -> str:
    if value is None:
        return ""
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    local = moment.astimezone(INDIA)
    return (
        local.strftime("%a %d %b, %I:%M %p")
        .replace(" 0", " ")
        .replace("AM", "am")
        .replace("PM", "pm")
    )


STATUS_WORDS = {
    "rescheduled": "New time suggested",
    "placed": "Waiting for the store",
    "ready": "Ready to collect",
    "open": "Waiting for an answer",
}


def status_label(value: str) -> str:
    return STATUS_WORDS.get(value) or value.replace("_", " ").capitalize()


def with_query(request: Request, **changes: Any) -> str:
    pairs = [(k, v) for k, v in request.query_params.multi_items() if k not in changes]
    for key, value in changes.items():
        if value is None:
            continue
        values = value if isinstance(value, list) else [value]
        pairs += [(key, str(item)) for item in values]
    query = urlencode(pairs)
    return f"{request.url.path}?{query}" if query else request.url.path


def safe_next(target: str | None, fallback: str = "/") -> str:
    if not target or not target.startswith("/") or target[1:2] in {"/", "\\"}:
        return fallback
    return target


def here(request: Request) -> str:
    if request.method == "GET":
        path = request.url.path
        return f"{path}?{request.url.query}" if request.url.query else path
    referer = urlsplit(request.headers.get("referer", ""))
    if referer.netloc != request.url.netloc:
        return "/"
    path = f"{referer.path}?{referer.query}" if referer.query else referer.path
    return safe_next(path)


ASSETS = ("app.css", "app.js", "htmx.min.js", "pay.js", "vendor/motion.js")


@cache
def asset_version() -> str:
    digest = hashlib.sha256()
    for name in ASSETS:
        digest.update((HERE / "static" / name).read_bytes())
    return digest.hexdigest()[:12]


def trade_words(text: str) -> str:
    return text.replace("bulk order", "maal parchi").replace("Bulk order", "Maal parchi")


def environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES)),
        autoescape=select_autoescape(["html"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["rupees"] = rupees
    env.filters["day"] = day
    env.filters["when"] = when
    env.filters["status"] = status_label
    env.filters["trade_words"] = trade_words
    env.filters["urlquote"] = lambda value: quote(str(value), safe="")
    env.globals["CATEGORIES"] = CATEGORY_NAMES
    env.globals["COLOURS"] = COLOUR_SWATCHES
    env.globals["FABRICS"] = FABRICS
    env.globals["with_query"] = with_query
    env.globals["here"] = here
    env.globals["asset_version"] = asset_version
    return env


ENV = environment()


def security_headers(policy: tuple[str, ...], private: bool) -> dict[str, str]:
    headers = {
        "Content-Security-Policy": "; ".join(policy),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "same-origin",
        "X-Frame-Options": "DENY",
    }
    headers["Cache-Control"] = "no-store" if private else "no-cache"
    return headers


WARNING_FLASHES = frozenset(
    {"pin_invalid", "pin_unknown", "store_created_pending", "review_not_reported"}
)


def flash_of(request: Request) -> str | None:
    return FLASHES.get(request.cookies.get(FLASH_COOKIE, ""))


def stamp_of(request: Request) -> tuple[str, str] | None:
    return STAMPS.get(request.cookies.get(FLASH_COOKIE, ""))


def flash_is_warning(request: Request) -> bool:
    return request.cookies.get(FLASH_COOKIE, "") in WARNING_FLASHES


def brand_of(request: Request) -> str:
    return str(request.app.state.settings.brand_name)


def html(
    request: Request,
    template: str,
    context: dict[str, Any],
    *,
    status: int = 200,
    pay: bool = False,
) -> HTMLResponse:
    page = ENV.get_template(template)
    body = page.render(
        request=request,
        brand=brand_of(request),
        flash=flash_of(request),
        flash_warning=flash_is_warning(request),
        stamp=stamp_of(request),
        **context,
    )
    headers = security_headers(PAY_POLICY if pay else BASE_POLICY, private=True)
    response = HTMLResponse(body, status_code=status, headers=headers)
    if FLASH_COOKIE in request.cookies:
        response.delete_cookie(FLASH_COOKIE, path="/")
    for cookie in context.get("set_cookies", ()):
        response.headers.append("set-cookie", cookie)
    return response


def fragment(request: Request, template: str, context: dict[str, Any]) -> HTMLResponse:
    page = ENV.get_template(template)
    body = page.render(request=request, brand=brand_of(request), **context)
    return HTMLResponse(body, headers=security_headers(BASE_POLICY, private=True))


def redirect(
    to: str, *, flash: str | None = None, cookies: list[str] | None = None, htmx: bool = False
) -> Response:
    response: Response
    if htmx:
        response = Response(status_code=204, headers={"HX-Redirect": to})
    else:
        response = RedirectResponse(to, status_code=303)
    if flash is not None:
        response.set_cookie(FLASH_COOKIE, flash, max_age=60, path="/", samesite="lax", secure=True)
    for cookie in cookies or ():
        response.headers.append("set-cookie", cookie)
    return response
