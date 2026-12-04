# Site terms: what each site allows, and what we do about it

Checked on 2026-12-02. Each page was fetched once with our User-Agent.
Quotes are word for word. Line breaks from the HTML are joined into single spaces.
robots.txt is covered separately by the dated copies in this folder; the worker checks it
before every request (`scraper/robots.py`).

## Wikibooks (en.wikibooks.org)

Three documents apply:

- **Page footer** (on every page, e.g. `tests/fixtures/wikibooks_category_recipes.html`):
  > Text is available under the Creative Commons Attribution-ShareAlike License; additional
  > terms may apply. By using this site, you agree to the Terms of Use and Privacy Policy.
- **Wikimedia Terms of Use**, effective 7 June 2023:
  <https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use>
- **Wikimedia Robot Policy**, made part of the Terms by section 12:
  <https://wikitech.wikimedia.org/wiki/Robot_policy>

### What they say

Terms of Use, section 4 ("Refraining from Certain Activities"). You may not engage in:

> Engaging in automated uses of the Project Websites that are abusive or disruptive of the
> services, violate acceptable usage policies where available, or have not been approved by
> the Wikimedia community;
>
> Disrupting the services by placing an undue burden on an API, Project Website or the
> networks or servers connected with a particular Project Website;

Terms of Use, section 7 ("Licensing of Content", Re-use):

> Reuse of content that we host is welcome, though exceptions exist for content contributed
> under "fair use" or similar exemptions under applicable copyright law. Any reuse must
> comply with the underlying license(s).

> When you reuse or redistribute a text page developed by the Wikimedia community, you agree
> to attribute the authors in any of the following fashions: Through hyperlink (where
> possible) or URL to the page or pages that you are reusing (since each page has a history
> page that lists all contributors, authors and editors);

> For each copy or modified version that you distribute, you agree to include a licensing
> notice stating which license the work is released under, along with either a hyperlink or
> URL to the text of the license or a copy of the license itself.

Terms of Use, section 12 ("API Terms"):

> By using our APIs, you agree to abide by all applicable policies governing the use of the
> APIs, which include but are not limited to the User-Agent Policy, the Robot Policy, and the
> API:Etiquette (collectively, "API Documentation"), which are incorporated into these Terms
> of Use by reference.

Robot Policy, the rules that apply to us (general rules and "Website rules"):

> Honor every directive in our robots.txt file.

> Always request content with an Accept-Encoding: gzip HTTP header to reduce bandwidth usage.

> When we reply with a 429 Too Many Requests status code respect the delay specified by the
> Retry-After header sent with the response.

> Always crawl the website via the /wiki/Article_name URLs, with no query parameters.

> If you're making read requests, do not emulate a browser - do not store cookies or execute
> javascript, unless you're not crawling the sites at high volume (so, more than 5 requests
> per second).

> Assuming you are following all of our best practices ideally, still ensure that the maximum
> concurrent number of requests is fewer than 10 overall, and keep the average requests per
> second below 20.

### What we do

| Rule | How we meet it | Where |
|---|---|---|
| Identify the bot | User-Agent with name, version and a contact URL | `scraper/config.py` |
| Honor robots.txt | Checked before every request; blocked URLs are `skipped` | `scraper/robots.py` (6b-1) |
| gzip | `requests` sends `Accept-Encoding: gzip, deflate` by default | — |
| 429 + Retry-After | Wait the given delay before retrying | step 7 |
| `/wiki/Title` URLs | Recipe pages: yes. Category pagination: **no**, see below | `sites.yaml`, `scraper/urls.py` |
| No browser emulation | Plain HTTP requests; no cookies kept, no JavaScript | `scraper/worker.py` |
| < 10 concurrent, < 20 req/s | About 1 request per second per worker; one shared limit per host | step 6c |
| Attribution (CC BY-SA) | Every stored page keeps its source URL; report, exports and UI credit Wikibooks under CC BY-SA 4.0 with a link | `pages.url`; steps 10, 12 |

**Deviation: category pagination uses a query parameter.** The category lists recipes
200 at a time. Its "next page" link points to `/w/index.php?title=Category:Recipes&pagefrom=…`,
which robots.txt blocks (`Disallow: /w/`). We rewrite it to
`/wiki/Category:Recipes?pagefrom=…`, which robots.txt allows. That still breaks the Robot
Policy's "no query parameters" rule. The other way to list a category, the Action API
(`/w/api.php?list=categorymembers`), is also under `/w/`, so robots.txt blocks it too. Each
scrape makes only a few of these requests (one per 200 recipes). We disclose this in the report.

**Fixtures in the repo:** unmodified copies of Wikibooks pages in a public repo. Each contains its
own licence footer (CC BY-SA 4.0, with link) and its source URL.
- `tests/fixtures/wikibooks_category_recipes.html`: <https://en.wikibooks.org/wiki/Category:Recipes>, fetched 2026-12-01.
- `tests/fixtures/wikibooks_guacamole.html`: <https://en.wikibooks.org/wiki/Cookbook:Guacamole_I>, fetched 2026-12-02.
- `tests/fixtures/wikibooks_banana_bread.html`: <https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I>, fetched 2026-12-02.

## Life & Lemons (life-and-lemons.com)

- **Legal disclaimer** (linked in the site footer): <https://life-and-lemons.com/legal-disclaimer/>
- There is also a privacy policy (<https://life-and-lemons.com/privacy-policy/>). It covers the
  site's visitors, not reuse of content, so we didn't fetch it. We collect no personal data.

### What it says

Section "Copyright":

> Contents and compilations published on these websites by the providers are subject to German
> copyright laws. Reproduction, editing, distribution as well as the use of any kind outside
> the scope of the copyright law require a written permission of the author or originator.
> I hereby grant written permission to to [sic] re-publish pictures from the website to another
> site when linking back both to the recipe and the main homepage www.lifeandlemons.com.
> Please do not re-post entire recipes on your page.

> Downloads and copies of these websites are permitted for private use only.

> The commercial use of our contents without permission of the originator is prohibited.

### What we do

- **Private, non-commercial use only.** Scraped Life & Lemons pages and recipes stay in our
  local database. They are a course exercise, and nothing is sold.
- **Nothing from Life & Lemons goes in the public repo.** That means no saved HTML, no test
  fixtures and no exports. Step 8's extraction tests for this site use a small hand-written page
  instead of a saved one.
- **Report and video:** show counts, titles and short snippets with a link to the original, never
  a full recipe.
- **Politeness:** robots.txt allows everything except `/wp-admin/`. The site is a small blog, so
  the 6c rate limit for this host will be at least as slow as for Wikibooks.

## TheMealDB (themealdb.com), the data behind Site B

Checked on 2026-12-04 (https://www.themealdb.com/api.php and /terms_of_use.php).

### What they say

- "You can use the test API key "1" during development of your app or for educational use"
- "You can scrape, copy and modify any content returned from the API, as long as you use the
  official end points."
- "Please do not scrape our website"
- "You cannot resell our API in any way without specific permission."
- Artwork: "must mention us as the source of the data"; "Most of our artwork is custom and is
  created by our users".

### What we do

- **One download through the official API**, with the free test key, for a course project:
  `testserver/fetch_mealdb.py`, 2 requests (meals starting with a and b). Their website is
  never scraped.
- **The 120 recipes are copied into the repo** (`testserver/mealdb.json`, allowed: "copy and
  modify any content returned from the API") and served by our own test server as Site B.
  Steps are split into lines and only the fields we use are kept.
- **Credit:** the README and report name TheMealDB as the source, with a link.
- **Photos aren't copied:** the JSON keeps each photo's TheMealDB address. The scraper's
  browser blocks requests to other hosts, so scrapes never fetch them; the UI shows them from
  TheMealDB, as a link to them would.
