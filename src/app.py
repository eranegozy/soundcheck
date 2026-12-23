import functools
import json
import os
from datetime import date

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from auth import init_auth
from inventory import InventoryError
from repository import get_repository
from stickers import sticker_payload
from storage import StorageError
from transactions import (
    CONDITIONS,
    MAX_CHECKOUT_DAYS,
    ItemState,
    TransactionError,
    condition_label,
    empty_transaction_row,
    generate_reservation_id,
    history_for_display,
    item_capabilities,
    item_state_dict,
    latest_return_date,
    local_today,
    parse_date,
    utc_timestamp,
    validate_cancel_reservation,
    validate_checkin,
    validate_checkout,
    validate_reserve,
)

app = Flask(
    __name__,
    template_folder="../templates",
    static_folder="../static",
)
init_auth(app)

CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "davisama@mit.edu")


@app.context_processor
def inject_site_config():
    return {"contact_email": CONTACT_EMAIL}


@app.after_request
def add_noindex_header(response):
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


repo = get_repository()


def _is_admin(kerberos: str) -> bool:
    try:
        return repo.is_admin(kerberos)
    except (InventoryError, TransactionError, StorageError):
        # Unreadable sheet: nobody can be confirmed as an admin.
        app.logger.exception("Could not read the admin list")
        return False


def require_admin(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not _is_admin(g.user["kerberos"]):
            abort(403)
        return view(*args, **kwargs)

    return wrapped


CONDITION_CHOICES = [
    ("ok", condition_label("ok")),
    ("component_missing", condition_label("component_missing")),
    ("problem", condition_label("problem")),
]


def enrich_item(item: dict, on_date: date, states: dict[str, ItemState]) -> dict:
    state = states.get(item["item_id"], ItemState())
    return {
        **item,
        **item_state_dict(state, on_date),
        "item_url": url_for("item_detail", item_id=item["item_id"]),
    }


def _public_base_url() -> str:
    return os.environ.get("PUBLIC_BASE_URL", request.url_root).rstrip("/")


def _public_item_url(item_id: str) -> str:
    return f"{_public_base_url()}{url_for('item_detail', item_id=item_id)}"


def _require_item(item_id: str) -> dict:
    item = repo.get_item(item_id)
    if item is None:
        abort(404)
    return item


def _render_item_content(item_id: str, on_date: date):
    item = repo.get_item(item_id)
    if item is None:
        abort(404)
    state = repo.load_item_state(item_id, on_date)
    transactions = repo.load_transactions(item_id)
    return render_template(
        "_item_content.html",
        item=item,
        error=None,
        status=item_state_dict(state, on_date),
        capabilities=item_capabilities(state, on_date),
        history=history_for_display(transactions),
        condition_choices=CONDITION_CHOICES,
        max_checkout_days=MAX_CHECKOUT_DAYS,
        min_return_date=on_date.isoformat(),
        max_return_date=latest_return_date(on_date).isoformat(),
    )


@app.route("/robots.txt")
def robots_txt():
    return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")


@app.route("/")
def index():
    return render_template("index.html")


@app.get("/api/inventory")
def api_inventory():
    try:
        on_date = local_today()
        inventory = repo.load_inventory()
        states = repo.load_all_item_states(on_date)
        items = [enrich_item(item, on_date, states) for item in inventory]
    except (InventoryError, TransactionError, StorageError) as e:
        return jsonify(
            {
                "items": [],
                "error": str(e),
                "is_admin": _is_admin(g.user["kerberos"]),
                "kerberos": g.user["kerberos"],
            }
        )

    return jsonify(
        {
            "items": items,
            "error": None,
            "is_admin": _is_admin(g.user["kerberos"]),
            "kerberos": g.user["kerberos"],
        }
    )


@app.route("/items/<item_id>")
def item_detail(item_id: str):
    return render_template("item.html", item_id=item_id)


@app.get("/items/<item_id>/fragment")
def item_fragment(item_id: str):
    try:
        return _render_item_content(item_id, local_today())
    except InventoryError as e:
        return render_template("_item_content.html", item=None, error=str(e)), 200
    except (TransactionError, StorageError) as e:
        item = repo.get_item(item_id)
        return render_template(
            "_item_content.html",
            item=item,
            error=str(e),
            status=None,
            capabilities=None,
            history=[],
            condition_choices=CONDITION_CHOICES,
        ), 200


@app.post("/items/<item_id>/checkout")
def checkout(item_id: str):
    _require_item(item_id)
    return_date_raw = request.form.get("projected_return_date", "").strip()

    try:
        if not return_date_raw:
            raise TransactionError("Projected return date is required.")
        projected_return = parse_date(return_date_raw, "projected_return_date")
        on_date = local_today()
        state = repo.load_item_state(item_id, on_date)
        validate_checkout(state, projected_return, on_date, g.user["kerberos"])

        row = empty_transaction_row()
        row.update(
            {
                "timestamp": utc_timestamp(),
                "action": "checkout",
                "name": g.user["name"],
                "kerberos": g.user["kerberos"],
                "projected_return_date": projected_return.isoformat(),
            }
        )
        repo.append_transaction(item_id, row)
        flash("Item checked out.", "success")
    except (InventoryError, TransactionError, StorageError) as e:
        flash(str(e), "error")

    return redirect(url_for("item_detail", item_id=item_id))


@app.post("/items/<item_id>/checkin")
def checkin(item_id: str):
    _require_item(item_id)
    condition = request.form.get("condition", "").strip()
    description = request.form.get("condition_description", "").strip()
    if condition == "ok":
        description = ""

    try:
        if not condition:
            raise TransactionError("Condition is required.")
        if condition not in CONDITIONS:
            raise TransactionError(f"Invalid condition: {condition!r}")
        if condition != "ok" and not description:
            raise TransactionError(
                "Condition notes are required when condition is not OK."
            )

        state = repo.load_item_state(item_id, local_today())
        validate_checkin(state)

        row = empty_transaction_row()
        row.update(
            {
                "timestamp": utc_timestamp(),
                "action": "checkin",
                "name": g.user["name"],
                "kerberos": g.user["kerberos"],
                "condition": condition,
                "condition_description": description,
            }
        )
        repo.append_transaction(item_id, row)
        flash("Item checked in.", "success")
    except (InventoryError, TransactionError, StorageError) as e:
        flash(str(e), "error")

    return redirect(url_for("item_detail", item_id=item_id))


@app.post("/items/<item_id>/change-condition")
def change_condition(item_id: str):
    _require_item(item_id)
    condition = request.form.get("condition", "").strip()
    description = request.form.get("condition_description", "").strip()
    if condition == "ok":
        description = ""

    try:
        if not condition:
            raise TransactionError("Condition is required.")
        if condition not in CONDITIONS:
            raise TransactionError(f"Invalid condition: {condition!r}")
        if condition != "ok" and not description:
            raise TransactionError(
                "Condition notes are required when condition is not OK."
            )

        row = empty_transaction_row()
        row.update(
            {
                "timestamp": utc_timestamp(),
                "action": "change_condition",
                "name": g.user["name"],
                "kerberos": g.user["kerberos"],
                "condition": condition,
                "condition_description": description,
            }
        )
        repo.append_transaction(item_id, row)
        flash("Condition updated.", "success")
    except (InventoryError, TransactionError, StorageError) as e:
        flash(str(e), "error")

    return redirect(url_for("item_detail", item_id=item_id))


@app.post("/items/<item_id>/reserve")
def reserve(item_id: str):
    _require_item(item_id)
    start_raw = request.form.get("reserve_start", "").strip()
    end_raw = request.form.get("reserve_end", "").strip()

    try:
        if not start_raw or not end_raw:
            raise TransactionError("Reservation dates are required.")
        reserve_start = parse_date(start_raw, "reserve_start")
        reserve_end = parse_date(end_raw, "reserve_end")
        if reserve_start > reserve_end:
            raise TransactionError("Reserve start must be on or before reserve end.")

        state = repo.load_item_state(item_id, local_today())
        validate_reserve(state, reserve_start, reserve_end)

        reservation_id = generate_reservation_id()
        row = empty_transaction_row()
        row.update(
            {
                "timestamp": utc_timestamp(),
                "action": "reserve",
                "name": g.user["name"],
                "kerberos": g.user["kerberos"],
                "reservation_id": reservation_id,
                "reserve_start": reserve_start.isoformat(),
                "reserve_end": reserve_end.isoformat(),
            }
        )
        repo.append_transaction(item_id, row)
        flash(f"Reservation created ({reservation_id}).", "success")
    except (InventoryError, TransactionError, StorageError) as e:
        flash(str(e), "error")

    return redirect(url_for("item_detail", item_id=item_id))


@app.post("/items/<item_id>/cancel-reservation")
def cancel_reservation(item_id: str):
    _require_item(item_id)
    reservation_id = request.form.get("reservation_id", "").strip()

    try:
        if not reservation_id:
            raise TransactionError("Reservation id is required.")
        state = repo.load_item_state(item_id, local_today())
        validate_cancel_reservation(state, reservation_id)

        row = empty_transaction_row()
        row.update(
            {
                "timestamp": utc_timestamp(),
                "action": "cancel_reservation",
                "name": g.user["name"],
                "kerberos": g.user["kerberos"],
                "reservation_id": reservation_id,
            }
        )
        repo.append_transaction(item_id, row)
        flash("Reservation cancelled.", "success")
    except (InventoryError, TransactionError, StorageError) as e:
        flash(str(e), "error")

    return redirect(url_for("item_detail", item_id=item_id))


@app.post("/admin/refresh-inventory")
@require_admin
def admin_refresh_inventory():
    def generate():
        try:
            for event in repo.refresh_inventory_stream():
                yield json.dumps(event) + "\n"
        except (InventoryError, StorageError) as e:
            yield json.dumps({"phase": "error", "message": str(e)}) + "\n"

    response = Response(generate(), mimetype="application/x-ndjson")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    return response


@app.route("/admin/print-qr")
@require_admin
def admin_print_qr():
    try:
        items = list(reversed(repo.load_inventory()))
    except (InventoryError, StorageError) as e:
        return render_template(
            "admin_print_qr.html",
            stickers=[],
            error=str(e),
            public_base_url=_public_base_url(),
        ), 200

    stickers = [
        sticker_payload(item, _public_item_url(item["item_id"])) for item in items
    ]
    return render_template(
        "admin_print_qr.html",
        stickers=stickers,
        error=None,
        public_base_url=_public_base_url(),
    )


if __name__ == "__main__":
    # Google Cloud Run requires the app to listen on the $PORT environment variable
    port = int(os.environ.get("PORT", 5000))
    app.run(debug=True, port=port)
