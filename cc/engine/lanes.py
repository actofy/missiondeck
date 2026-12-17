"""The 25 lanes. A lane whose flow is not built says so. Nothing here turns a lane on."""

# group, slug, name, shape. `built` is whether this repo can run that shape with stand-ins.
LANES = (
    ("Grow", "market-to-reel", "Short video and social posts", "publish", True),
    ("Grow", "long-video", "Long video, pins and covers", "publish", False),
    ("Grow", "comment-reply", "Comments and DMs", "publish", False),
    ("Grow", "website-pages", "Website pages and blog", "handoff", False),
    ("Grow", "search-answers", "SEO and AI answers", "watch", False),
    ("Grow", "backlinks", "Backlinks and PR", "publish", False),
    ("Grow", "outreach", "Outreach and partnerships", "publish", False),
    ("Grow", "creators", "Creators, UGC and referrals", "publish", False),
    ("Grow", "paid-ads", "Paid ads", "publish", False),
    ("Grow", "market-watch", "Competitors and market", "watch", False),
    ("Convert", "store-listing", "Store listing text and keywords", "publish", True),
    ("Convert", "product-pages", "Custom product pages", "publish", False),
    ("Convert", "store-events", "In-app events and promo text", "publish", False),
    ("Convert", "localization", "Localization", "handoff", False),
    ("Convert", "pricing", "Pricing and paywall", "handoff", False),
    ("Convert", "onboarding", "Onboarding", "handoff", False),
    ("Keep", "review-reply", "Store reviews", "publish", False),
    ("Keep", "support-inbox", "Support inbox", "publish", False),
    ("Keep", "retention", "Retention and lifecycle messages", "handoff", False),
    ("Keep", "crashes", "Crashes and bugs", "handoff", False),
    ("Run", "tracking-health", "Analytics and tracking health", "watch", True),
    ("Run", "billing", "Billing and revenue", "watch", False),
    ("Run", "releases", "App releases", "handoff", False),
    ("Run", "policy", "Policy and compliance", "watch", False),
    ("Run", "self-improvement", "Spend and self-improvement", "watch", False),
)

MODES = ("off", "propose", "make_and_hold", "granted")
MODE_WORD = {"off": "Off", "propose": "Propose", "make_and_hold": "Make and hold", "granted": "Granted"}


def catalog() -> list[dict]:
    return [{"group": g, "slug": slug, "name": name, "shape": shape, "built": built} for g, slug, name, shape, built in LANES]
