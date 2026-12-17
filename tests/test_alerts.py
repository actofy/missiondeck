

def test_r30_release_is_unconfirmed_until_the_store_shows_it_live(conn):  # REVIEW R30
    from cc import product, stores
    assert product.store_check(conn, "demo", "1.7.0") == "unconfirmed"
    stores.put(conn, "demo", "ios", "versions", "all", {"versions": [], "live": {"version": "1.7.0", "state": "READY_FOR_SALE"}, "editable": None}, "api")
    assert product.store_check(conn, "demo", "1.7.0") == "confirmed"
    assert product.store_check(conn, "demo", "1.8.0") == "unconfirmed"
