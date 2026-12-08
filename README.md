# Vastra Vibe

**Your neighbourhood cloth market, kept like a shopkeeper's khata.**

Find the stores around you, join the ones you trust, fill your bag and pick it up at the
counter. Every store keeps its own regulars, its own prices and its own parchis. No online
payment: you pay at the store.

- **Buyers** browse nearby stores by PIN code, become members, and order to pick up.
- **Sellers** run their shop, their products and their members in one place.
- **Stores** trade goods with each other using a maal parchi.

## Run it locally

You need Docker Desktop and [uv](https://docs.astral.sh/uv/) on Windows with PowerShell.

```powershell
./tasks.ps1 setup      # first time only
./tasks.ps1 up
./tasks.ps1 migrate
./tasks.ps1 run-api    # open https://localhost:8443
```

Sign up on the site, then run `./tasks.ps1 make-admin you@example.com` so you can approve
your first store.

Want to help? Read [Contributing](CONTRIBUTING.md).

PIN code data: India Post via [data.gov.in](https://data.gov.in), Government Open Data
License – India.
