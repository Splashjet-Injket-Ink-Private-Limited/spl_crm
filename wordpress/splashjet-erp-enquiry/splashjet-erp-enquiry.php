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
