# WordPress website → ERP Enquiry: complete step-by-step setup

Goal: every enquiry form submitted on the WordPress website appears in the ERP **Enquiry** list with source **Website**, next to the Facebook / Instagram ones.

```
Visitor fills form on WordPress
        │
        ▼
WordPress server (our plugin signs the data with a secret)
        │  POST, signed
        ▼
ERP  /api/method/spl_crm.api.website.submit   →   new Enquiry (source = Website)
```

The ERP side is **already built** (no ERP code change needed). You only do: A) ERP settings, B) install plugin on WordPress, C) test, D) go live.

---------------------------------------------------------------------------

## Part A. ERP settings (about 5 minutes)

**Step A1. Make a secret.** On any terminal (e.g. the ERP server) run:

    openssl rand -hex 32

Copy the long text it prints (64 characters). This is your secret. Keep it private.

**Step A2. Put the secret in the ERP.**
1. Log in to https://erp.splashjetink.com as System Manager.
2. In the search bar type **Enquiry Integration Settings** and open it.
3. Tick **Website Form** (under "Sources").
4. Find **Website Signing Secret** (section "Website Form"). Paste the secret from A1.
5. Click **Save**.

If the Website Signing Secret already had a value, use that same value in Part B instead of making a new one (click the field to reveal it).

---------------------------------------------------------------------------

## Part B. WordPress (about 15 minutes)

Ask your WordPress admin / hosting for: wp-admin login, and file access (cPanel File Manager or FTP) to edit `wp-config.php`.

**Step B1. Take a backup** of the site (hosting panel backup, or UpdraftPlus). Always before changing wp-config.php.

**Step B2. Find out which form plugin the site uses.** wp-admin → Plugins. Look for one of:
Contact Form 7, WPForms, Elementor Pro (Forms), Gravity Forms. The plugin below supports all four. If it is something else (Forminator, Ninja Forms, Fluent Forms), tell the developer before continuing.

**Step B3. Add the secret to wp-config.php.**
File: `wp-config.php` (in the website's main folder, same place as the `wp-content` folder).
Find this line:

    /* That's all, stop editing! Happy publishing. */

Paste ABOVE it (replace the secret with yours from Part A):

    define( 'SPL_ERP_SECRET', 'PASTE_THE_64_CHARACTER_SECRET_HERE' );

Optional extra lines (same place, only if needed):

    // Send only some forms. Use form IDs or titles, comma separated. Empty/absent = all forms.
    // Form IDs look like: cf7-123, wpforms-45, gravity-2, elementor-<form name>
    // define( 'SPL_ERP_FORMS', 'cf7-123,Contact Us' );

    // Only if the site is behind Cloudflare (so ERP records the visitor's IP, not Cloudflare's):
    // define( 'SPL_ERP_IP_HEADER', 'HTTP_CF_CONNECTING_IP' );

    // Treat every form submit as the visitor's consent to be contacted (decide with management; default is off):
    // define( 'SPL_ERP_CONSENT_RESPONSE', true );

Save the file.

**Step B4. Create the plugin file.**
Path on the server: `wp-content/plugins/splashjet-erp-enquiry/splashjet-erp-enquiry.php`
1. In File Manager open `wp-content/plugins/`.
2. Create a folder named `splashjet-erp-enquiry`.
3. Inside it create a file named `splashjet-erp-enquiry.php`.
4. Paste the **complete code from "Plugin code" at the bottom of this document**. Save.

(Alternative: wp-admin → Plugins → Add New → Upload Plugin, and upload the ready zip. Source file in this repo: `apps/spl_crm/wordpress/splashjet-erp-enquiry/splashjet-erp-enquiry.php`.)

**Step B5. Activate.** wp-admin → Plugins → find **Splashjet ERP Enquiry** → Activate. If you see a white screen / error, deactivate by renaming the folder and send the error to the developer.

**Step B6. Check your form has the right fields.** The ERP needs at least **phone OR email OR WhatsApp**. The plugin recognises fields by their name/label:

| ERP field | Form field names it recognises |
|---|---|
| Name | name, full name, your-name, contact name |
| Email | email, your-email, email address (or any "email" type field) |
| Phone | phone, mobile, mobile number, contact number, your-phone (or any "tel" type field) |
| WhatsApp | whatsapp, whatsapp number |
| Company | company, company name, business name, organization |
| City / State / Pincode / Country | city, state, pincode / zip / postal code, country |
| Product | product, product of interest, interested in, service |
| Message | message, comments, enquiry, details, requirement |

Anything else the visitor types is still saved: it is added to the enquiry message as "Label: answer". Fields named like "consent / agree / privacy / terms" set the consent tick in the ERP (with "marketing / offers / newsletter" in the name, the marketing consent).
If a form has no recognised phone/email field, rename the field label (e.g. "Mobile Number").

---------------------------------------------------------------------------

## Part C. Test (about 10 minutes)

**Step C1.** Open the website in a normal browser window, add `?utm_source=test&utm_campaign=wp-test` at the end of the page URL, and press Enter. (Tests campaign tracking.)

**Step C2.** Go to the page with the enquiry form and submit it with: Name "Test Person", a real mobile number, email, message "Test enquiry, please ignore".

**Step C3.** In the ERP open the **Enquiry** list. Within a few seconds a new enquiry should show: source **Website**, your name/phone/email, `utm_source = test`, `utm_campaign = wp-test`, and the message starting "Website form: <form title>".

**Step C4. Duplicate check.** The same submission must not appear twice (it will not: each submission has one unique ID).

**Step C5. If nothing appeared**, check in this order:

| What you see | Meaning | Fix |
|---|---|---|
| Nothing in ERP, no log | Plugin not sending | Is `SPL_ERP_SECRET` defined? Is the plugin active? Is the form one of the four supported plugins? Is `SPL_ERP_FORMS` excluding it? |
| ERP: Integration Request (search "Integration Request", source Website) shows Failed | ERP got it but could not save | Open it, read the error, send to developer |
| WordPress `wp-content/debug.log` has `[spl-erp] attempt 1 failed: 403` | Secret in wp-config differs from ERP | Copy the secret again exactly (no spaces) |
| `failed: 404` | Website Form not ticked in ERP | Tick it (Step A2.3) |
| `failed: 400` | Form has no phone/email | See Step B6 |
| `failed: 0` / timeout / 5xx | ERP unreachable | Plugin retries 6 times automatically (5, 10, 15, 20, 25 minutes apart) |

To see WordPress errors temporarily add in wp-config.php: `define('WP_DEBUG', true); define('WP_DEBUG_LOG', true); define('WP_DEBUG_DISPLAY', false);` then read `wp-content/debug.log`. Remove after testing.

**Step C6. Clean up** the test enquiry (delete it in the ERP) and remove any debug lines from wp-config.php.

---------------------------------------------------------------------------

## Part D. Go live checklist

- [ ] Secret is only in `wp-config.php` and the ERP (never in the browser, chat, or email)
- [ ] Test enquiry arrived with correct name, phone, email, campaign values
- [ ] Consent decision made (`SPL_ERP_CONSENT_RESPONSE` on/off) and the form shows a privacy line
- [ ] If behind Cloudflare: `SPL_ERP_IP_HEADER` set
- [ ] Sales team knows to filter Enquiry by Source = Website
- [ ] Spam: keep the form's CAPTCHA/reCAPTCHA on. Contact Form 7 and WPForms already block spam before our plugin sees it

Known limits (by design):
- Only forms from the four supported plugins are sent. Forms hard-coded in the theme are not.
- Spam submissions that pass your form plugin's spam check are still sent.
- File uploads are not sent (the ERP endpoint accepts text only).
- Submissions in ERP are the same fields as the Facebook/Instagram ones, so existing matching (existing customer/lead/contact tagging) applies automatically.

---------------------------------------------------------------------------

## Plugin code

File: `wp-content/plugins/splashjet-erp-enquiry/splashjet-erp-enquiry.php`  (paste everything, including the first `<?php` line)

```php
<?php
/**
 * Plugin Name: Splashjet ERP Enquiry
 * Description: Sends every submission of Contact Form 7, WPForms, Elementor Pro Forms and Gravity Forms to the Splashjet ERP as an Enquiry (spl_crm.api.website.submit).
 * Version: 1.0.0
 * Author: Splashjet Ink
 * License: MIT
 *
 * Configuration: add to wp-config.php (above "That's all, stop editing"):
 *
 *   define( 'SPL_ERP_SECRET', 'the Website Signing Secret from Enquiry Integration Settings' );
 *   // optional:
 *   define( 'SPL_ERP_URL', 'https://erp.splashjetink.com/api/method/spl_crm.api.website.submit' );
 *   define( 'SPL_ERP_FORMS', '' );              // comma separated form IDs/titles to send; empty = all forms
 *   define( 'SPL_ERP_IP_HEADER', '' );          // e.g. 'HTTP_CF_CONNECTING_IP' when behind Cloudflare; empty = REMOTE_ADDR
 *   define( 'SPL_ERP_CONSENT_RESPONSE', false ); // true = treat every submit as consent to be contacted
 *
 * The secret stays on this server. It is never printed into a page.
 */

defined( 'ABSPATH' ) || exit;

final class SPL_ERP_Enquiry {

	const DEFAULT_URL = 'https://erp.splashjetink.com/api/method/spl_crm.api.website.submit';
	const COOKIE      = 'spl_attr';
	const RETRY_HOOK  = 'spl_erp_retry';
	const MAX_TRIES   = 6;

	/** normalized field key => ERP field. First match wins. */
	const ALIASES = array(
		'name'          => array( 'name', 'full_name', 'fullname', 'your_name', 'contact_name', 'first_name' ),
		'email'         => array( 'email', 'your_email', 'email_address', 'e_mail', 'work_email' ),
		'phone'         => array( 'phone', 'mobile', 'mobile_no', 'mobile_number', 'phone_number', 'contact_number', 'telephone', 'tel', 'your_phone', 'your_mobile' ),
		'whatsapp'      => array( 'whatsapp', 'whatsapp_no', 'whatsapp_number' ),
		'business_name' => array( 'business_name', 'company', 'company_name', 'business', 'organization', 'organisation', 'firm' ),
		'city'          => array( 'city', 'town', 'your_city' ),
		'state'         => array( 'state', 'province', 'region' ),
		'pincode'       => array( 'pincode', 'pin_code', 'zip', 'zip_code', 'postal_code', 'postcode' ),
		'country'       => array( 'country' ),
		'product'       => array( 'product', 'product_of_interest', 'interested_in', 'service', 'your_product' ),
		'message'       => array( 'message', 'your_message', 'comments', 'comment', 'enquiry', 'inquiry', 'details', 'requirement', 'requirements', 'description' ),
	);

	public static function init() {
		add_action( 'wp_footer', array( __CLASS__, 'print_attribution_script' ) );
		add_action( self::RETRY_HOOK, array( __CLASS__, 'retry' ), 10, 2 );

		// Contact Form 7
		add_action( 'wpcf7_mail_sent', array( __CLASS__, 'from_cf7' ) );
		add_action( 'wpcf7_mail_failed', array( __CLASS__, 'from_cf7' ) );
		// WPForms
		add_action( 'wpforms_process_complete', array( __CLASS__, 'from_wpforms' ), 10, 4 );
		// Elementor Pro forms
		add_action( 'elementor_pro/forms/new_record', array( __CLASS__, 'from_elementor' ), 10, 2 );
		// Gravity Forms
		add_action( 'gform_after_submission', array( __CLASS__, 'from_gravity' ), 10, 2 );
	}

	// ------------------------------------------------------------------ form plugin adapters

	/** @param WPCF7_ContactForm $form */
	public static function from_cf7( $form ) {
		$sub = class_exists( 'WPCF7_Submission' ) ? WPCF7_Submission::get_instance() : null;
		if ( ! $sub ) {
			return;
		}
		$fields = array();
		foreach ( (array) $sub->get_posted_data() as $key => $value ) {
			if ( 0 === strpos( $key, '_wpcf7' ) || 'g-recaptcha-response' === $key ) {
				continue;
			}
			$fields[] = array( 'key' => $key, 'label' => $key, 'value' => $value, 'type' => '' );
		}
		self::dispatch( 'cf7-' . $form->id(), $form->title(), $fields );
	}

	public static function from_wpforms( $fields, $entry, $form_data, $entry_id ) {
		$out = array();
		foreach ( (array) $fields as $f ) {
			if ( in_array( $f['type'] ?? '', array( 'hidden', 'html', 'divider', 'pagebreak', 'captcha', 'password' ), true ) ) {
				continue;
			}
			$out[] = array( 'key' => $f['name'] ?? '', 'label' => $f['name'] ?? '', 'value' => $f['value'] ?? '', 'type' => $f['type'] ?? '' );
		}
		self::dispatch( 'wpforms-' . ( $form_data['id'] ?? '' ), $form_data['settings']['form_title'] ?? 'WPForms', $out );
	}

	public static function from_elementor( $record, $handler ) {
		$out = array();
		foreach ( (array) $record->get( 'fields' ) as $id => $f ) {
			if ( in_array( $f['type'] ?? '', array( 'hidden', 'html', 'recaptcha', 'recaptcha_v3', 'password' ), true ) ) {
				continue;
			}
			$out[] = array( 'key' => $id, 'label' => ( $f['title'] ?? '' ) ?: $id, 'value' => $f['value'] ?? '', 'type' => $f['type'] ?? '' );
		}
		$name = $record->get_form_settings( 'form_name' );
		self::dispatch( 'elementor-' . ( $name ?: $record->get_form_settings( 'id' ) ), $name ?: 'Elementor form', $out );
	}

	public static function from_gravity( $entry, $form ) {
		$out = array();
		foreach ( (array) $form['fields'] as $field ) {
			if ( in_array( $field->type, array( 'hidden', 'html', 'section', 'page', 'captcha', 'password' ), true ) ) {
				continue;
			}
			if ( ! empty( $field->inputs ) && is_array( $field->inputs ) ) {
				$parts = array();
				foreach ( $field->inputs as $input ) {
					$v = rgar( $entry, (string) $input['id'] );
					if ( '' !== $v ) {
						$parts[] = $v;
					}
				}
				$value = implode( ' ', $parts );
			} else {
				$value = rgar( $entry, (string) $field->id );
			}
			$out[] = array( 'key' => $field->adminLabel ?: $field->label, 'label' => $field->label, 'value' => $value, 'type' => $field->type );
		}
		self::dispatch( 'gravity-' . $form['id'], $form['title'], $out );
	}

	// ------------------------------------------------------------------ mapping

	private static function norm( $s ) {
		return trim( preg_replace( '/[^a-z0-9]+/', '_', strtolower( remove_accents( (string) $s ) ) ), '_' );
	}

	private static function flatten( $value ) {
		if ( is_array( $value ) ) {
			$value = implode( ', ', array_filter( array_map( array( __CLASS__, 'flatten' ), $value ), 'strlen' ) );
		}
		return trim( wp_strip_all_tags( (string) $value ) );
	}

	/** Turn a list of {key,label,value,type} into the ERP body fields. Unmapped answers go into the message. */
	public static function map_fields( array $fields ) {
		$body  = array();
		$extra = array();
		foreach ( $fields as $f ) {
			$value = self::flatten( $f['value'] ?? '' );
			if ( '' === $value ) {
				continue;
			}
			$k      = self::norm( $f['key'] ?: $f['label'] );
			$l      = self::norm( $f['label'] );
			$type   = strtolower( $f['type'] ?? '' );
			$target = null;

			foreach ( self::ALIASES as $erp => $names ) {
				if ( in_array( $k, $names, true ) || in_array( $l, $names, true ) ) {
					$target = $erp;
					break;
				}
			}
			if ( ! $target && 'email' === $type ) {
				$target = 'email';
			} elseif ( ! $target && in_array( $type, array( 'tel', 'phone' ), true ) ) {
				$target = 'phone';
			}
			if ( preg_match( '/consent|agree|terms|privacy/', $k . ' ' . $l ) ) {
				if ( preg_match( '/market|offer|news|promo/', $k . ' ' . $l ) ) {
					$body['consent_marketing'] = true;
				} else {
					$body['consent_response'] = true;
				}
				continue;
			}
			if ( $target && ! isset( $body[ $target ] ) ) {
				$body[ $target ] = $value;
			} else {
				$extra[] = ( $f['label'] ?: $f['key'] ) . ': ' . $value;
			}
		}
		if ( $extra ) {
			$body['message'] = trim( ( $body['message'] ?? '' ) . "\n\n" . implode( "\n", $extra ) );
		}
		return $body;
	}

	// ------------------------------------------------------------------ sending

	private static function wanted( $form_id, $title ) {
		$only = defined( 'SPL_ERP_FORMS' ) ? trim( (string) SPL_ERP_FORMS ) : '';
		if ( '' === $only ) {
			return true;
		}
		$list = array_map( 'trim', explode( ',', $only ) );
		return in_array( (string) $form_id, $list, true ) || in_array( (string) $title, $list, true );
	}

	private static function visitor_ip() {
		$h = defined( 'SPL_ERP_IP_HEADER' ) && SPL_ERP_IP_HEADER ? SPL_ERP_IP_HEADER : 'REMOTE_ADDR';
		$v = isset( $_SERVER[ $h ] ) ? trim( explode( ',', (string) $_SERVER[ $h ] )[0] ) : '';
		return filter_var( $v, FILTER_VALIDATE_IP ) ? $v : '';
	}

	private static function attribution() {
		$out = array();
		if ( empty( $_COOKIE[ self::COOKIE ] ) ) {
			return $out;
		}
		$c = json_decode( wp_unslash( $_COOKIE[ self::COOKIE ] ), true );
		if ( ! is_array( $c ) ) {
			return $out;
		}
		foreach ( array( 'utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'gclid', 'fbclid', 'landing_page' ) as $k ) {
			if ( ! empty( $c[ $k ] ) && is_string( $c[ $k ] ) ) {
				$out[ $k ] = substr( sanitize_text_field( $c[ $k ] ), 0, 1000 );
			}
		}
		return $out;
	}

	public static function dispatch( $form_id, $title, array $fields ) {
		try {
			error_log( "[spl-erp] form submitted: {$form_id} ({$title})" );
			if ( ! defined( 'SPL_ERP_SECRET' ) || ! SPL_ERP_SECRET ) {
				error_log( '[spl-erp] NOT SENT: SPL_ERP_SECRET is not defined in wp-config.php' );
				return;
			}
			if ( ! self::wanted( $form_id, $title ) ) {
				error_log( "[spl-erp] NOT SENT: form {$form_id} is excluded by SPL_ERP_FORMS" );
				return;
			}
			$body = self::map_fields( $fields );
			if ( empty( $body['phone'] ) && empty( $body['email'] ) && empty( $body['whatsapp'] ) ) {
				error_log( "[spl-erp] form {$form_id}: no phone/email/whatsapp found, not sent" );
				return;
			}
			if ( defined( 'SPL_ERP_CONSENT_RESPONSE' ) && SPL_ERP_CONSENT_RESPONSE && ! isset( $body['consent_response'] ) ) {
				$body['consent_response'] = true;
			}
			$body['message']            = trim( 'Website form: ' . $title . ( ! empty( $body['message'] ) ? "\n" . $body['message'] : '' ) );
			$body['submission_id']      = wp_generate_uuid4();   // same id on every retry, so no duplicates
			$body['page_url']           = wp_get_referer() ?: home_url( add_query_arg( array() ) );
			$body['visitor_ip']         = self::visitor_ip();
			$body['visitor_user_agent'] = substr( (string) ( $_SERVER['HTTP_USER_AGENT'] ?? '' ), 0, 500 );
			$body                       = array_merge( $body, self::attribution() );
			$raw                        = wp_json_encode( $body, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES );
			self::post( $raw, 1 );
		} catch ( \Throwable $e ) {
			error_log( '[spl-erp] ' . $e->getMessage() ); // never break the visitor's form
		}
	}

	private static function post( $raw, $attempt ) {
		$url = defined( 'SPL_ERP_URL' ) && SPL_ERP_URL ? SPL_ERP_URL : self::DEFAULT_URL;
		$sig = 'sha256=' . hash_hmac( 'sha256', $raw, SPL_ERP_SECRET );
		$res = wp_remote_post( $url, array(
			'timeout' => 15,
			'headers' => array( 'Content-Type' => 'application/json', 'X-SPL-Signature' => $sig ),
			'body'    => $raw,
		) );
		$code = is_wp_error( $res ) ? 0 : (int) wp_remote_retrieve_response_code( $res );
		if ( 200 === $code ) {
			error_log( '[spl-erp] sent OK to ERP' );
			return true;
		}
		error_log( sprintf( '[spl-erp] attempt %d failed: %s', $attempt, $code ?: ( is_wp_error( $res ) ? $res->get_error_message() : 'no response' ) ) );
		// 400/403/404 will not get better by retrying (bad data, wrong secret, source switched off)
		$retryable = 0 === $code || 429 === $code || $code >= 500;
		if ( $retryable && $attempt < self::MAX_TRIES ) {
			wp_schedule_single_event( time() + 300 * $attempt, self::RETRY_HOOK, array( $raw, $attempt + 1 ) );
		}
		return false;
	}

	public static function retry( $raw, $attempt ) {
		self::post( $raw, (int) $attempt );
	}

	// ------------------------------------------------------------------ campaign attribution (first touch, 30 days)

	public static function print_attribution_script() {
		?>
<script>
(function(){try{
var C="<?php echo esc_js( self::COOKIE ); ?>";
if(document.cookie.indexOf(C+"=")>-1)return;
var q=new URLSearchParams(location.search),o={landing_page:location.href.split("#")[0]};
["utm_source","utm_medium","utm_campaign","utm_content","utm_term","gclid","fbclid"].forEach(function(k){if(q.get(k))o[k]=q.get(k)});
document.cookie=C+"="+encodeURIComponent(JSON.stringify(o))+";path=/;max-age=2592000;SameSite=Lax";
}catch(e){}})();
</script>
		<?php
	}
}

SPL_ERP_Enquiry::init();
```
