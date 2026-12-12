<?php
/**
 * Splashjet: send Contact Form 7 enquiries (forms 45, 18548, 77) to ERP (spl_crm) in real time.
 *
 * Install: WordPress admin -> Snippets -> Add New (Code Snippets plugin) -> paste everything
 * below the "<?php" line -> "Run snippet everywhere" -> Save Changes and Activate.
 *
 * Requires in wp-config.php (same value as "Website Secret" in ERP Enquiry Integration Settings):
 *     define('SPL_CRM_WEBSITE_SECRET', '<secret from ERP>');
 *
 * Runs only after the form passed validation/spam checks and the normal email was sent.
 * If ERP cannot be reached, the email still goes out and the PHP error log gets
 * "SPL CRM: enquiry not sent to ERP: ...".
 */
add_action('wpcf7_mail_sent', function ($contact_form) {
    if (!defined('SPL_CRM_WEBSITE_SECRET') || !class_exists('WPCF7_Submission')) return;
    $submission = WPCF7_Submission::get_instance();
    if (!$submission) return;

    // CF7 field name -> ERP field, per form ID (the same names mean different things in different forms)
    $maps = [
        45 => [
            'text-639' => 'name', 'email-916' => 'email', 'tel-870' => 'phone',
            'text-663' => 'city', 'text-664' => 'country', 'text-641' => 'product',
            'textarea-979' => 'message',
            'acceptance-110' => 'consent_marketing',
        ],
        18548 => [
            'text-969' => 'name', 'email-958' => 'email', 'tel-637' => 'phone',
            'text-326' => 'city', 'text-164' => 'country', 'text-943' => 'business_name',
            'select-527' => 'Department', 'textarea-46' => 'message',
            'acceptance-358' => 'consent_response', 'acceptance-135' => 'consent_marketing',
        ],
        77 => [
            'text-969' => 'name', 'email-958' => 'email', 'tel-637' => 'phone',
            'text-943' => 'city', 'text-155' => 'country', 'text-326' => 'product',
            'textarea-46' => 'message',
            'acceptance-980' => 'consent_response', 'acceptance-209' => 'consent_marketing',
        ],
    ];
    $form_id = (int) $contact_form->id();
    $map = isset($maps[$form_id]) ? $maps[$form_id] : [];

    $val = function ($v) { return trim(is_array($v) ? implode(', ', $v) : (string) $v); };
    $payload = ['submission_id' => wp_generate_uuid4()];
    $lines = ['Form: ' . $contact_form->title() . ' (#' . $form_id . ')'];
    $message = '';

    foreach ($submission->get_posted_data() as $key => $v) {
        $v = $val($v);
        if ($v === '' || strpos($key, '_') === 0 || strpos($key, 'g-recaptcha') === 0) continue;
        $to = isset($map[$key]) ? $map[$key] : null;
        if ($to === 'consent_response' || $to === 'consent_marketing') {
            if ($v !== '0') $payload[$to] = true;
        } elseif ($to === 'message') {
            $message = $v;
        } elseif ($to === 'Department') {
            if (stripos($v, 'select') !== 0) $lines[] = 'Department: ' . $v;
        } elseif ($to) {
            $payload[$to] = $v;
        } elseif (strpos($key, 'acceptance') !== 0) {
            // unknown form or new field: fall back by type, otherwise keep it in the message
            if (strpos($key, 'email') === 0 && empty($payload['email']))     $payload['email'] = $v;
            elseif (strpos($key, 'tel') === 0 && empty($payload['phone']))   $payload['phone'] = $v;
            else $lines[] = $key . ': ' . $v;
        }
    }
    if (empty($payload['email']) && empty($payload['phone'])) return;
    if ($message !== '') $lines[] = $message;
    $payload['message'] = implode("\n\n", $lines);

    $payload['page_url']           = (string) $submission->get_meta('url');
    $payload['visitor_ip']         = (string) $submission->get_meta('remote_ip');
    $payload['visitor_user_agent'] = (string) $submission->get_meta('user_agent');
    foreach (['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'gclid', 'fbclid'] as $k) {
        if (!empty($_COOKIE[$k])) $payload[$k] = sanitize_text_field(wp_unslash($_COOKIE[$k]));
    }

    $body = wp_json_encode($payload);
    $response = wp_remote_post('https://erp.splashjetink.com/api/method/spl_crm.api.website.submit', [
        'timeout'     => 10,
        'headers'     => [
            'Content-Type'    => 'application/json',
            'X-SPL-Signature' => 'sha256=' . hash_hmac('sha256', $body, SPL_CRM_WEBSITE_SECRET),
        ],
        'body'        => $body,
        'data_format' => 'body',
    ]);
    if (is_wp_error($response) || wp_remote_retrieve_response_code($response) !== 200) {
        error_log('SPL CRM: enquiry not sent to ERP: ' . (is_wp_error($response)
            ? $response->get_error_message()
            : wp_remote_retrieve_response_code($response) . ' ' . wp_remote_retrieve_body($response)));
    }
});
