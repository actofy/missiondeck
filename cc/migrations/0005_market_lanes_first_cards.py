"""The Market is split into lanes (cc/market_lanes.py), and each lane keeps the cards its runs find. The reels kept before the lanes existed
would leave every lane empty until its first live run; this gives each lane those reels as its first cards, on one "stored" run. A lane that
already has a run is left as it is, so running it twice changes nothing."""
NAME = "market lanes start with the reels already kept"


def run(conn):
    from cc import market_lanes
    return market_lanes.seed_all(conn)
