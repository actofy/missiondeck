"""Who a row belongs to. There is one user, `me`, until a login exists. The app id is the same string already stored in `mission.app`."""
from cc import config

USER_ID = "me"
KINDS = ("store", "outreach")


def kind_of_spec(spec: dict | None) -> str:
    """A yaml with no kind is a store app. Demo is the first of those."""
    k = str((spec or {}).get("kind") or "store")
    return k if k in KINDS else "store"


def row(conn, app_id: str, user_id: str = USER_ID) -> dict | None:
    found = conn.execute("SELECT * FROM app_account WHERE app_id=? AND user_id=?", (app_id, user_id)).fetchone()
    return dict(found) if found else None


def require(conn, app_id: str, user_id: str = USER_ID) -> dict:
    """The registry row, or KeyError. Callers that already pass an app id keep passing it."""
    found = row(conn, app_id, user_id)
    if found is None:
        raise KeyError(app_id)
    return found


def kind(conn, app_id: str, user_id: str = USER_ID) -> str:
    """Registry kind, else the yaml. A missing app is a store app so the old path keeps working until seed runs."""
    found = row(conn, app_id, user_id)
    if found:
        return found["kind"]
    return kind_of_spec(config.apps().get(app_id))
