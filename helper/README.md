# Helper chatbot

A single Cloudflare Worker that serves a mobile-friendly chat page at **helper.pacheriya.com**, calls the
Claude API server-side (your API key never touches the browser), and progressively gets cheaper by
semantic-caching every answer. Repeated questions return cached answers in ~50 ms for ₹0 — only genuinely new
questions hit Anthropic, and when they do the cheapest model that fits the question is picked (Haiku first).

## Setup (one time)

```bash
cd helper

# 1. Create the D1 database and paste the id into wrangler.toml
wrangler d1 create nd-helper
# → copy database_id into wrangler.toml (the empty "" field)

# 2. Set the secrets (never committed)
wrangler secret put ANTHROPIC_API_KEY     # from platform.claude.com/keys/api-keys
wrangler secret put HELPER_PASSWORD       # any word you'll type once on each device

# 3. Deploy
wrangler deploy

# 4. Point helper.pacheriya.com at the worker
#    Cloudflare → DNS → add a CNAME helper → nd-helper.workers.dev (proxied, orange cloud)
#    Then: Workers & Pages → nd-helper → Triggers → add Custom Domain helper.pacheriya.com
```

## Daily use

- Open **helper.pacheriya.com** on PC or phone. First time: enter the HELPER_PASSWORD (saved in that
  browser).
- **Notes** button → add "project knowledge" entries (facts/fixes/decisions). The bot folds them into the
  system prompt for every future reply, so it keeps getting smarter about your world.
- The header strip shows: free cached hits · total cached Q&As · notes count. The more you use it, the more
  of your questions return as free cached answers.

## Cost shape

- **Workers AI embeddings**: 100k/day free, then ~₹5/million — cheap enough that semantic caching is
  effectively free.
- **Anthropic API** — paid per token on your own key:
  - Haiku (default): ~₹0.7 per short Q&A
  - Sonnet (for debug/explain/refactor): ~₹2 per Q&A
  - Opus (only for code-generation / planning): ~₹10 per Q&A
- **Repeat questions**: free (served from the cache, no API hit).
