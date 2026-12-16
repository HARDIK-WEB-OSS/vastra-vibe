# Vastra Vibe

**Your neighbourhood cloth market, kept like a shopkeeper's khata.**

Find the stores around you, join the ones you trust, fill your bag and pick it up at the
counter. Every store keeps its own regulars, its own prices and its own parchis. No online
payment: you pay at the store.

**[Open the website](https://vastravibe.indiasouthcentral.cloudapp.azure.com)** ·
**[Download the Android app (APK)](https://vastravibe.indiasouthcentral.cloudapp.azure.com/download/android)**

The APK needs Android 7 or newer. Your phone will ask you to allow installs from your browser.

## What you can do

**Buyers**

- Find stores near your PIN code and ask to join the ones you like.
- Fill one bag from many stores. Each store gets its own slip.
- Order to pick up, book a visit, or ask a store for something you can't find.
- Review a store after a real pickup, visit or order. Every review is verified.

**Sellers**

- Open a store and add products with photos, sizes, colours and stock.
- Choose who sees your products and prices: everyone, or members only.
- Handle pickup orders, visits, requests and members in one place, and reply to reviews.

**Store to store**

- Connect with retailers, wholesalers and manufacturers.
- Order stock in bulk on a *maal parchi*, then review each other as trade partners.

## A few words from the bazaar

| Word | Meaning |
|---|---|
| Khata | A shopkeeper's ledger. The whole site is designed to look like one. |
| Parchi | The paper slip you get with an order. |
| Maal | Goods or stock. |

## Under the hood

Python and FastAPI, server-rendered pages with a little htmx, PostgreSQL with row-level
security so each store's data stays its own, and TigerBeetle for the ledger. Automated tests
check that members-only prices never reach anyone else.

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

## License

Vastra Vibe is released under the [MIT License](LICENSE).
