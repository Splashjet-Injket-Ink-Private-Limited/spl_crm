# Website form → ERP Enquiry: integration guide for the web developer

Each form submission on the website becomes an **Enquiry** in the ERP. The ERP tags it as a new person or as an existing customer, lead or contact. It does not create customers or leads.

## How it works (important)

```
Visitor's browser ──POST──▶ YOUR website server ──signed POST──▶ ERP
   (no secret here)          (holds the secret)                 /api/method/spl_enquiry.api.website.submit
```

- **Never put the secret in browser JavaScript.** Anyone can read it there and send fake enquiries.
- Your server signs the **exact bytes** it sends, using HMAC-SHA256 and the shared secret, and puts the result in the header `X-SPL-Signature: sha256=<hex>`.
- Your server also forwards the **visitor's** IP address and browser user agent. Without them, the consent record would show your server's IP.
- You get the secret from the ERP admin (Enquiry Integration Settings → Website Signing Secret). Keep it in an environment variable, not in the code.

## Endpoint

| | |
|---|---|
| URL | `https://erp.splashjetink.com/api/method/spl_enquiry.api.website.submit` |
| Method | `POST` only |
| Headers | `Content-Type: application/json`, `X-SPL-Signature: sha256=<hex>` |
| Body | JSON object, at most 64 KB |
| Rate limit | 120 requests per minute per sending IP |

## Body fields

| Field | Required | Notes |
|---|---|---|
| `submission_id` | **yes** | A UUID made **once per form submission**, in the browser (`crypto.randomUUID()`). Re-sending the same ID never creates a second enquiry, so retries are safe. |
| `name` | | Person's name |
| `business_name` | | |
| `phone` | one of phone / email / whatsapp | Any format; Indian numbers are stored as `+91XXXXXXXXXX` |
| `email` | one of phone / email / whatsapp | |
| `whatsapp` | | |
| `city`, `state`, `pincode`, `country` | | |
| `product` | | Product of interest |
| `message` | | Up to 10,000 characters |
| `consent_response` | | `true` if the visitor agreed to be contacted about this enquiry |
| `consent_marketing` | | `true` if the visitor agreed to marketing messages |
| `page_url` | | Page the form was on |
| `landing_page` | | First page of the visit |
| `utm_source`, `utm_medium`, `utm_campaign`, `utm_content`, `utm_term` | | From the landing URL |
| `gclid` / `fbclid` | | Google / Facebook click ID from the landing URL |
| `visitor_ip` | recommended | The visitor's IP (your server fills this) |
| `visitor_user_agent` | recommended | The visitor's `User-Agent` header (your server fills this) |
| `website` | | **Honeypot.** Add a hidden, empty input named `website`. Bots fill it in; real visitors don't. A filled honeypot is accepted with 200 and then discarded. |

The ERP records the consent date and time itself.

## Responses

| Status | Body | Meaning |
|---|---|---|
| 200 | `{"ok": true}` | Saved (or a repeat of a submission already saved) |
| 400 | `{"ok": false, "error": "..."}` | Bad data, e.g. missing `submission_id`, or neither phone nor email given. Fix and send again. |
| 403 | `{"ok": false, "error": "bad signature"}` | Wrong secret, or the body was changed after signing |
| 404 | `{"ok": false, "error": "not available"}` | The website source is switched off in the ERP |
| 413 | | Body larger than 64 KB |
| 429 | | Too many requests; wait and retry |
| 500 | `{"ok": false, ...}` | Saved to the ERP log but not yet as an enquiry; the ERP team can recover it. Retrying with the same `submission_id` is safe. |

## 1. Browser snippet (posts to YOUR server, no secret)

```html
<form id="enquiry-form">
  <input name="name" placeholder="Name">
  <input name="business_name" placeholder="Business name">
  <input name="phone" placeholder="Mobile">
  <input name="email" type="email" placeholder="Email">
  <input name="city" placeholder="City">
  <input name="product" placeholder="Product of interest">
  <textarea name="message" placeholder="Message"></textarea>
  <label><input type="checkbox" name="consent_response" checked> Contact me about this enquiry</label>
  <label><input type="checkbox" name="consent_marketing"> Send me offers and updates</label>
  <!-- honeypot: hidden from people, bots fill it -->
  <input name="website" tabindex="-1" autocomplete="off" style="position:absolute;left:-9999px" aria-hidden="true">
  <button type="submit">Send</button>
</form>
<script>
(function () {
  const form = document.getElementById("enquiry-form");
  const qs = new URLSearchParams(location.search);
  // keep the first landing page and campaign parameters for the visit
  if (!sessionStorage.getItem("spl_landing")) {
    sessionStorage.setItem("spl_landing", location.href);
    ["utm_source","utm_medium","utm_campaign","utm_content","utm_term","gclid","fbclid"].forEach(k => {
      if (qs.get(k)) sessionStorage.setItem("spl_" + k, qs.get(k));
    });
  }
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(form);
    const body = {
      submission_id: form.dataset.sid || (form.dataset.sid = crypto.randomUUID()), // same ID on retry
      name: f.get("name"), business_name: f.get("business_name"), phone: f.get("phone"),
      email: f.get("email"), city: f.get("city"), product: f.get("product"), message: f.get("message"),
      consent_response: f.get("consent_response") === "on",
      consent_marketing: f.get("consent_marketing") === "on",
      website: f.get("website"),
      page_url: location.href,
      landing_page: sessionStorage.getItem("spl_landing"),
    };
    ["utm_source","utm_medium","utm_campaign","utm_content","utm_term","gclid","fbclid"].forEach(k => {
      const v = sessionStorage.getItem("spl_" + k); if (v) body[k] = v;
    });
    const res = await fetch("/enquiry-relay", {   // YOUR server route, same site
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
    });
    if (res.ok) { form.reset(); delete form.dataset.sid; alert("Thank you, we will contact you soon."); }
    else { alert("Sorry, please try again."); }
  });
})();
</script>
```

## 2a. Server relay: Node.js (Express)

```js
// npm i express ; secret in env: SPL_WEBSITE_SECRET
const express = require("express");
const crypto = require("crypto");
const app = express();
app.use(express.json({ limit: "64kb" }));
app.set("trust proxy", true); // if behind a proxy/CDN, so req.ip is the visitor

app.post("/enquiry-relay", async (req, res) => {
  const body = { ...req.body, visitor_ip: req.ip, visitor_user_agent: req.get("user-agent") || "" };
  const raw = JSON.stringify(body);                       // sign EXACTLY these bytes
  const sig = "sha256=" + crypto.createHmac("sha256", process.env.SPL_WEBSITE_SECRET).update(raw).digest("hex");
  try {
    const r = await fetch("https://erp.splashjetink.com/api/method/spl_enquiry.api.website.submit", {
      method: "POST", headers: { "Content-Type": "application/json", "X-SPL-Signature": sig }, body: raw,
    });
    res.status(r.ok ? 200 : 502).json({ ok: r.ok });
  } catch (e) {
    res.status(502).json({ ok: false });
  }
});
app.listen(3000);
```

## 2b. Server relay: PHP

```php
<?php // enquiry-relay.php ; secret in env: SPL_WEBSITE_SECRET
$in = json_decode(file_get_contents("php://input"), true) ?: [];
$in["visitor_ip"] = $_SERVER["REMOTE_ADDR"] ?? "";          // or the CDN's client-IP header
$in["visitor_user_agent"] = $_SERVER["HTTP_USER_AGENT"] ?? "";
$raw = json_encode($in, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
$sig = "sha256=" . hash_hmac("sha256", $raw, getenv("SPL_WEBSITE_SECRET"));
$ch = curl_init("https://erp.splashjetink.com/api/method/spl_enquiry.api.website.submit");
curl_setopt_array($ch, [
  CURLOPT_POST => true, CURLOPT_POSTFIELDS => $raw, CURLOPT_RETURNTRANSFER => true, CURLOPT_TIMEOUT => 15,
  CURLOPT_HTTPHEADER => ["Content-Type: application/json", "X-SPL-Signature: $sig"],
]);
curl_exec($ch);
$code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
http_response_code($code === 200 ? 200 : 502);
header("Content-Type: application/json");
echo json_encode(["ok" => $code === 200]);
```

## 3. Test with curl (from a terminal, not the browser)

```bash
SECRET='paste-the-website-secret'      # from Enquiry Integration Settings
BODY='{"submission_id":"'"$(cat /proc/sys/kernel/random/uuid)"'","name":"Test Person","phone":"9876543210","email":"test@example.com","message":"Test enquiry, please ignore","consent_response":true,"page_url":"https://example.com/contact"}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')"
curl -sS -X POST 'https://erp.splashjetink.com/api/method/spl_enquiry.api.website.submit' \
  -H 'Content-Type: application/json' -H "X-SPL-Signature: $SIG" --data-binary "$BODY"
# expected: {"ok": true}
```

Sending the same `BODY` again returns `{"ok": true}` and does **not** create a second enquiry.
