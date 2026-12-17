"""The `scale.initiative` card template: a scoped engineering handoff for a Web2App quiz, retention lifecycle or paid-scale initiative."""
from cc import product, templates
from cc.missions import Card
from cc.templates import Draft, Template


def _build_scale_card(conn, app: str, d: Draft) -> Card:
    return product.build_engineering_card(
        conn, app, kind="product_feature", repo_id="web" if "quiz" in d.title.lower() else "app",
        title=d.title, why=d.why, root_cause=d.why,
        files=["src/app/quiz/", "src/lib/stripe.ts"] if "quiz" in d.title.lower() else ["lib/features/"],
        plan=[
            "Design the funnel/lifecycle flow and PostHog event tracking.",
            f"Implement {d.title} cleanly behind a feature flag or preview route.",
            "Run automated tests and open a Draft PR.",
        ],
        verify_metric=d.target_metric or "install_to_trial",
        cites=d.cites,
    )


templates.register(Template(
    "scale.initiative",
    "High-leverage $50K MRR initiative (Web2App quiz, retention lifecycle, or paid scale). Builds an Engineering Blueprint + Cursor prompt.",
    "Writes a scoped engineering handoff brief and Cursor prompt (with 1-click Linear sync). Never auto-merges or activates paid spend.",
    ("theme", "target_metric"),
    _build_scale_card,
))
