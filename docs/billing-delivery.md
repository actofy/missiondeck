# How the Queue verifies purchase delivery

A green delivery check means that each first paid production charge in the observed sample had one eligible RevenueCat purchase event in the app's PostHog project. The Queue records the observation time and counts. It cannot infer delivery for other customers or establish that the repair increased revenue. The separate collector check tests that Command Center counted new events correctly.

## What is compared

1. Read the bound Supabase project's subscription mirror for accounts with recent billing activity. Check the app's internal-user rule and exclude internal accounts. Supabase provides the candidate accounts. The [RevenueCat subscription record](https://www.revenuecat.com/docs/api-v2/subscription-data-model) establishes production environment, purchased ownership and original owner.
2. Inspect the complete [subscription transaction history](https://www.revenuecat.com/docs/api-v2/subscription-transactions) for eligible App Store and Play Store subscriptions. The first transaction with positive USD gross must fall within the post-fix window. A paid conversion following a free trial qualifies. An existing subscriber's renewal does not.
3. Match the store, product and **store transaction ID** to the [RevenueCat event delivered to PostHog](https://www.revenuecat.com/docs/integrations/third-party-integrations/posthog). Only a positive initial purchase or paid trial conversion outside the internal cohort can qualify. An explicit sandbox marker, duplicate event or ambiguous reference prevents confirmation. A verified production RevenueCat transaction supplies the environment when the matching PostHog event omits it.
4. Return the number of sampled charges and exact matches. If any sampled charge remains unmatched, the check stays unverified. A missing match alone cannot distinguish a delivery delay from a missing event property or an integration problem.

## Scope and privacy

Reads use existing credentials scoped to the app's Supabase project, RevenueCat project and PostHog project. RevenueCat's transaction endpoint requires `customer_information:subscriptions:read`. No test purchase is created and no provider settings are changed.

A local read-only join uses account and transaction identifiers in memory. The PostHog query compares a fresh salted [SHA-1 digest](https://posthog.com/docs/sql/functions#sha1) of each transaction tuple. Raw identifiers, emails, transaction hashes, salts and provider responses are excluded from the card, model prompt and local receipts.

One attempt examines up to eight Supabase mirror rows, twelve eligible subscriptions and twenty transactions per subscription. More rows, incomplete pages, transferred or unclear ownership, missing fields or unavailable permissions leave the check unverified. A mirror that never received a purchase cannot supply it for this sample. The check covers ordinary mobile subscription purchases with the documented event names and transaction references. Other stores, non-subscription purchases and custom event mappings require their own verification.
