## Network Doctor 9.85

#### agent version 2.9.47   ·   mobile 1.98.0   ·   phone agent 1.2.0

- **Parental / device controls for the phone agent, set from the admin app.** On the Phones tab, each phone now has a "Parental controls" sheet: turn controls on, a daily screen-time limit, a bedtime window when the phone rests, per-app daily limits (YouTube, Instagram, WhatsApp, Facebook), and "safe content" which blocks adult apps and forces a family-safe DNS (adult websites blocked, Google/YouTube safe-search on). The decision of what to block lives in the agent's tested rule engine; the phone shows a plain block screen with the reason, and the agent itself and the system UI can never be blocked, so a phone is never bricked. The PC stores each phone's policy and serves it to the agent over the tunnel; only a signed-in Pro user can change it. Works for company handsets and, openly installed, a child's phone.

