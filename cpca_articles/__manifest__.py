{
    "name": "CPCA Articles",
    "version": "20.0.1.1.0",
    "category": "Website",
    "summary": "Write, edit and publish CPCA Resources and Insights to the CPCA website",
    "author": "Dibon Ltd",
    "website": "https://www.dibon.co.ke",
    "license": "LGPL-3",
    "description": """
CPCA Articles
=============
Write, edit and publish CPCA Resources and Insights; the CPCA website backend reads
only published articles over the Odoo Nexus REST API (below) or the JSON-2 API.

Nexus REST API (preferred)
--------------------------
Read-only GET routes, authenticated with an Odoo Nexus API key
(``Authorization: Bearer <key>``); no database header and no Odoo user needed:

* ``/api/v1.0/cpca/categories`` and ``/api/v1.0/cpca/resource-types``
* ``/api/v1.0/cpca/articles?kind=&featured=`` (both optional; featured: true/false/1/0)
* ``/api/v1.0/cpca/articles/<kind>/<slug>``
* ``/api/v1.0/cpca/articles/<kind>/<slug>/files/<key>`` (key: cover, download, img-<id>)

Bodies are the same JSON the JSON-2 methods return, including ``false`` (status 200)
for an article or file that is not published. The key must have "Access all
endpoints" or the five "CPCA: ..." endpoints ticked (Nexus > API Users). Requests
show in the Nexus request log. Archive an endpoint to switch its route off.

Once the website uses these routes, the integration user and its API key below are no
longer needed: delete the key, then archive the user.

JSON-2 API (previous setup)
---------------------------
The website called the ``cpca_published_*`` / ``cpca_active_list`` methods with
JSON-2, as the integration user below.

Website integration user
------------------------
* Create an **internal** user (e.g. "CPCA Website") whose only groups are the default
  internal-user group ("Role / User") and **CPCA Website Integration**. That group has no
  section on the user form: enable developer mode, then add the user under
  Settings > Users & Companies > Groups > "CPCA Website Integration" > Users.
* Do **not** give it Articles / User or Articles / Manager (or any app group new users get
  by default): access rows are OR-ed, so those would let it read drafts.

API key and expiry
------------------
* Odoo creates an API key for the logged-in user: an administrator sets the integration
  user's password, logs in **as that user**, opens Preferences > Security > API Keys >
  Create API Key, chooses scope **RPC**, and puts the key in the backend's
  ``ODOO_CONTENT_API_KEY``.
* The key expires. Only system administrators may create keys without an expiry
  (``res.users.apikeys._check_expiration_date``); for other users the limit is the largest
  "API Keys maximum duration days" of their groups. CPCA Website Integration is not a
  "light" group, so this user is in the regular tier (90 days) and the dialog offers only
  1 Day or 1 Month. Pick 1 Month and rotate before expiry: create the new key, update the
  backend, restart it, then delete the old key.
* An expired key shows as repeated backend log lines
  ``Content lookup failed: Odoo content request ... failed (HTTP 401).`` and 503 responses
  (\"temporarily unavailable\") on the website's content pages.
""",
    "depends": ["base", "mail", "odoo_nexus"],
    "data": [
        "security/cpca_articles_groups.xml",
        "security/ir.access.csv",
        "data/cpca_taxonomy_data.xml",
        "data/cpca_nexus_endpoints.xml",
        "views/cpca_article_views.xml",
        "views/cpca_taxonomy_views.xml",
        "views/cpca_menus.xml",
    ],
    "installable": True,
    "application": True,
}
