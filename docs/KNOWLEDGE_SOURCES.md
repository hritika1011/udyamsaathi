# Knowledge base sources

The list of websites used to build UdyamSaathi's knowledge base (Phase 5), and the
websites we tried and didn't use.

- **The source of truth is `backend/knowledge/sources.yaml`.** This page explains it. If you
  change a source there, update this page too.
- Only official sites are allowed: `https://` on `.gov.in` / `.nic.in`, plus a short list
  of official non-gov sites (`mudra.org.in`, `standupmitra.in`, `ondc.org`). The app
  refuses to start if `sources.yaml` has any other site (`app/rag/sources.py`).
- Pages are downloaded by `python -m app.rag.ingest` with a plain User-Agent and a
  2-second pause between requests to the same site. No logins, forms or portal
  submissions are automated (hard rule 8).
- The checks below are from **22–23 Dec 2026**. Government sites change often, so re-check
  with `python -m app.rag.ingest --refresh`.

## 1. Sources in the knowledge base

"Chunks" is how many ~1,000-character passages the text gave on 22 Dec 2026. "Used by" is
the roadmap steps (rules in `requirements.yaml`) that cite the source.

| # | id | What it is | URL | Type | Status | Chunks | Used by |
|---|---|---|---|---|---|---|---|
| 1 | `udyam_portal` | Udyam Registration portal (Ministry of MSME) | https://udyamregistration.gov.in/UdyamRegistration.aspx | HTML | ✅ works | 2 | `udyam` |
| 2 | `fssai_licensing_regs` | FSSAI Licensing & Registration of Food Businesses Regulations (compendium) | https://www.fssai.gov.in/upload/uploadfiles/files/Compendium_Licensing_Regulations.pdf | PDF | ✅ works (the main FSSAI source) | 250 | `fssai_basic`, `fssai_state`, `fssai_central` |
| 3 | `fssai_labelling_regs` | FSSAI Labelling & Display Regulations, 2020 | https://foscos.fssai.gov.in/ | HTML | ❌ **fails**: the site needs JavaScript (0 characters of text) | 0 | `food_label_rules`, `create_label` |
| 4 | `legal_metrology_pc_rules` | Legal Metrology (Packaged Commodities) Rules, 2011 | https://consumeraffairs.gov.in/pages/legal-metrology-acts | HTML | ⚠️ works, but weak: an index page, not the rules | 3 | `legal_metrology_label`, `create_label` |
| 5 | `gst_registration_cbic` | CBIC – GST FAQs | https://cbic-gst.gov.in/faq.html | HTML | ⚠️ works, but CBIC labels it "ACES Archives" (older FAQs) | 143 | `gst_check` |
| 6 | `gst_registration_guide` | GST portal – Registration user guide (Normal Taxpayer manual) | https://tutorial.gst.gov.in/userguide/registration/Apply_for_Registration_Normal_Taxpayer.htm | HTML | ✅ works | 114 | `gst_check` |
| 7 | `cdsco_cosmetics_rules` | CDSCO – Cosmetics | https://cdsco.gov.in/opencms/opencms/en/Cosmetics/cosmetics/ | HTML | ✅ works | 10 | `cosmetics_note` |
| 8 | `uidai_enrolment` | UIDAI – Aadhaar enrolment and update | https://uidai.gov.in/en/enrolment-and-updates | HTML | ✅ works | 4 | `aadhaar` |
| 9 | `pmjdy` | Pradhan Mantri Jan Dhan Yojana – scheme details | https://pmjdy.gov.in/scheme | HTML | ✅ works | 2 | `bank_account` |
| 10 | `income_tax_epan` | Income Tax Department e-filing portal (for Instant e-PAN) | https://www.incometax.gov.in/iec/foportal/ | HTML | ⚠️ works, but weak: the home page, not the e-PAN help page | 9 | `pan` |
| 11 | `ondc` | ONDC (Open Network for Digital Commerce) | https://ondc.org/ | HTML | ❌ **fails**: the site needs JavaScript (292 characters) | 0 | `seller_account` |
| 12 | `mudra` | MUDRA – Offerings (Shishu, Kishore, Tarun) | https://www.mudra.org.in/Offerings | HTML | ✅ works | 23 | `scheme_finance`, scheme `mudra` |
| 13 | `mudra_faq` | MUDRA – FAQs | https://www.mudra.org.in/Home/ShowFaq | HTML | ✅ works | 2 | scheme `mudra` |
| 14 | `standup_india` | Stand-Up India scheme | https://www.standupmitra.in/Home/SUISchemes | HTML | ✅ works | 7 | scheme `standup_india` |
| 15 | `pmegp` | PMEGP (KVIC) | https://www.kviconline.gov.in/pmegpeportal/pmegphome/index.jsp | HTML | ❌ **fails**: the server returned HTTP 502 (on both days) | 0 | schemes `pmegp_rural`, `pmegp_urban` |
| 16 | `pm_vishwakarma` | PM Vishwakarma (Ministry of MSME) | https://pmvishwakarma.gov.in/ | HTML | ⏳ added in Phase 7 (page downloaded fine on 23 Dec 2026; run ingest) | – | scheme `pm_vishwakarma` |
| 17 | `kswdc_udyogini` | Udyogini – Karnataka State Women's Development Corporation | https://kswdc.karnataka.gov.in/21/udyogini/en | HTML | ⏳ added in Phase 7 (page downloaded fine on 23 Dec 2026; run ingest) | – | scheme `karnataka_udyogini` |

**Total:** 12 of 15 sources work, giving 569 chunks (before Phase 7 added sources 16–17; run `python -m app.rag.ingest --only pm_vishwakarma` and `--only kswdc_udyogini`).

Scheme facts (Phase 7) are in `backend/app/rules/schemes.yaml`; the Udyam / FSSAI datasheets in `backend/app/rules/forms.yaml`.

Roadmap steps with **no** source (advice, not law): `product_photos`,
`marketplace_listing`, `bookkeeping_basics`.

### Websites by organisation

| Organisation | Website |
|---|---|
| Ministry of MSME | udyamregistration.gov.in |
| Food Safety and Standards Authority of India (FSSAI) | fssai.gov.in, foscos.fssai.gov.in |
| Department of Consumer Affairs (Legal Metrology) | consumeraffairs.gov.in |
| Central Board of Indirect Taxes and Customs (CBIC) | cbic-gst.gov.in |
| GST Network (GST portal) | tutorial.gst.gov.in |
| Central Drugs Standard Control Organisation (CDSCO) | cdsco.gov.in |
| Unique Identification Authority of India (UIDAI) | uidai.gov.in |
| Department of Financial Services (PMJDY) | pmjdy.gov.in |
| Income Tax Department | incometax.gov.in |
| ONDC (set up by DPIIT) | ondc.org |
| MUDRA (a SIDBI subsidiary) | mudra.org.in |
| SIDBI – Stand-Up India | standupmitra.in |
| Khadi and Village Industries Commission (KVIC) – PMEGP | kviconline.gov.in |
| Ministry of MSME – PM Vishwakarma | pmvishwakarma.gov.in |
| Karnataka State Women's Development Corporation | kswdc.karnataka.gov.in |

## 1b. Watch pages and how often sources are checked (Phase 5b)

The freshness watcher (`python -m app.freshness.watch`) downloads every source again.
- **Documents** (section 1): if the words changed, the source is re-indexed and marked
  `needs_review`, and the team gets an alert. Spacing, line breaks, "Last updated <date>"
  and visitor counters don't count as changes.
- **Watch pages** ("What's new" / circulars lists): only their links are saved, never
  indexed. A new link on our topics (labelling, registration, licence, amendment,
  scheme, circular, …) is reported to the team, which decides whether to add it as a source.

`check: daily` in `sources.yaml` = checked every day; everything else is checked on Mondays.

| id | What it is | URL | Check | Links (23 Dec 2026) |
|---|---|---|---|---|
| `udyam_circulars` | Udyam – circulars / notifications | https://udyamregistration.gov.in/Circular.aspx | weekly | 51 |
| `cbic_gst_whats_new` | CBIC GST home page ("What's new", notifications) | https://cbic-gst.gov.in/ | daily | 46 |
| `consumer_affairs_whats_new` | Department of Consumer Affairs – What's new (Legal Metrology) | https://consumeraffairs.gov.in/pages/whats-new | weekly | 131 |
| `mudra_circulars` | MUDRA – circulars | https://www.mudra.org.in/Home/Circulars | weekly | 68 |

Documents checked daily: `fssai_licensing_regs` and `fssai_labelling_regs` (labels and
licences matter most for food sellers).

**No watch page for these (checked 22–23 Dec 2026):**
| Organisation | Why |
|---|---|
| FSSAI (fssai.gov.in, "What's new" / notifications / advisories, and its sitemap) | Every page is a 754-byte JavaScript shell with no links. Its two documents are checked daily instead |
| KVIC / PMEGP (kviconline.gov.in) | Its robots.txt says `Disallow: /`, so we don't fetch it. The PMEGP page also returned 502 |
| Ministry of MSME (msme.gov.in) | It returns HTTP 403 to scripts |

The watcher obeys robots.txt and waits 2 seconds between requests to the same site.

## 2. Websites tried and not used

These were checked while choosing the sources. Several return **HTTP 200 but with an
error or "app shell" page instead of the document**. The ingest rejects those
automatically: a PDF must start with `%PDF`, and a page must have at least 300 characters
of text.

| Tried for | URL | Result (22–23 Dec 2026) |
|---|---|---|
| FSSAI labelling | https://www.fssai.gov.in/upload/uploadfiles/files/Compendium_Labelling_Display_Regulations.pdf | 404 |
| FSSAI labelling | https://fssai.gov.in/cms/food-safety-and-standards-regulations.php | 200, but almost empty (754 bytes, loaded by JavaScript) |
| FSSAI (FoSCoS FAQ) | https://foscos.fssai.gov.in/assets/docs/FAQ-FoSCoS.pdf | 200, but HTML (the app page), not a PDF |
| Legal Metrology rules PDF | https://consumeraffairs.nic.in/sites/default/files/file-uploads/legalmetrology/1525690393_Packaged%20Commodities%20Rules%2C%202011.pdf | No response (the old nic.in site is gone) |
| Legal Metrology | https://consumeraffairs.nic.in/organisation-and-units/division/legal-metrology/acts-rules | No response |
| Legal Metrology | https://consumeraffairs.gov.in/pages/acts-and-rule | 200, a general index of all acts (less specific than the page we use) |
| Legal Metrology | https://doca.gov.in/legalmetrology/ | 200, the same content as consumeraffairs.gov.in |
| Legal Metrology | https://legalmetrology.nic.in/ | 502 |
| Udyam FAQ | https://udyamregistration.gov.in/docs/udyam-registration-faq.pdf | 200, but a small HTML page, not a PDF |
| Udyam | https://udyamregistration.gov.in/Government-India/Ministry-MSME-registration.htm | 200, but the same small HTML page |
| Aadhaar | https://uidai.gov.in/en/my-aadhaar/get-aadhaar.html | 404 |
| PMJDY | https://pmjdy.gov.in/about | 200, works (we used `/scheme`, which has the scheme details) |
| PMJDY | https://pmjdy.gov.in/faq | 404 |
| e-PAN | https://www.incometax.gov.in/iec/foportal/help/how-to-apply-for-pan | 404 |
| e-PAN | https://www.incometax.gov.in/iec/foportal/help/e-filing-instant-e-pan | 404 |
| e-PAN | https://www.incometax.gov.in/iec/foportal/help/instant-e-pan | 404 |
| e-PAN | https://www.incometax.gov.in/iec/foportal/help/e-filing-instant-e-pan-faq, …/e-pan-faq, …/how-to-get-instant-e-pan, …/how-to-instant-e-pan, …/individual/instant-e-pan | 404 (checked on 22 Dec) |
| e-PAN | https://eportal.incometax.gov.in/iec/foservices/ | 200, but the login app (JavaScript), with no help text |
| ONDC | https://ondc.org/about-ondc/, https://ondc.org/faq/, https://ondc.org/faqs/, https://ondc.org/sellers/ | 404 |
| PMEGP | https://www.kviconline.gov.in/pmegp/, https://www.kviconline.gov.in/pmegpeportal/jsp/pmegponline.jsp | 502 |
| GST guide | https://tutorial.gst.gov.in/userguide/registration/index.htm | 200, but only a JavaScript shell (22 characters of text). We found the real manual page through its table of contents (`whxdata/toc*.new.js`) |
| GST guide | https://tutorial.gst.gov.in/userguide/registration/Goods_and_Services_Tax_FAQ_Tutorial_Pipepline.htm | 200, but a firewall "Request Rejected" page |
| GST | https://www.gst.gov.in | 200, but a tiny redirect page (244 bytes) |
| GST rates | https://cbic-gst.gov.in/gst-goods-services-rates.html | 200, works, but not needed (rates aren't in scope) |

## 3. To do for the team

1. **FSSAI Labelling & Display Regulations:** find the direct PDF link on fssai.gov.in
   (Regulations → Labelling and Display). Put it in `fssai_labelling_regs` and set
   `type: pdf`. This one matters for every food seller's label.
2. **Legal Metrology (Packaged Commodities) Rules, 2011:** find the direct PDF on
   consumeraffairs.gov.in and set `type: pdf`.
3. **Instant e-PAN:** find a help page or PDF on incometax.gov.in with plain text.
4. **ONDC:** find a plain page or PDF (e.g. a seller guide).
5. **PMEGP:** check KVIC again; if it's still down, find the scheme guidelines PDF on
   another official site (e.g. msme.gov.in).
6. Decide whether to drop `gst_registration_cbic` (archived FAQs).

7. Find an FSSAI "What's new" page with plain HTML (or an RSS feed) to use as a watch page.

After changing a URL, run `cd backend && .venv/bin/python -m app.rag.ingest --only <id>`,
then update the tables above.
