"""Offline tests for email_intake parsing: layouts copied from real info@ mails, people and numbers made up.
No site, no database, no network."""

import unittest

from spl_crm.integrations import email_intake as ei

WEBSITE_TEXT = """Name: Test Person
Business Email: test.person@example.com
Phone Number: 08884400000
City: bangalore
Country: India
Product Of Interest: 008
Description: Need Quote for 70ml and 500ml
Data Consent To Response: on
Data Consent To Market: on
---
Date: December 21, 2026
Time: 11:58 am
Page URL:
https://splashjet-ink.com/products/7x-bulk-ink-solution-for-epson-008/
User Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36
(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36
Remote IP: 203.0.113.9
Powered by: Elementor
"""

WEBSITE_NEW_PRODUCT = """Name: Test Person
Business Email:
test.person@example.com
Phone Number: 9800000000
City: Habra
Country: India
Product Of Interest:
Description:
All colours 1 ltr price please
Data Consent To Respond & Market:
---
Date: December 21, 2026
Time: 11:13 pm
Page URL:
https://splashjet-ink.com/products/ink-for-canon/
Remote IP: 203.0.113.9
"""

IM_HTML = (
	"<title>Business Enquiry for Ink For Canon IPF TM5250 &amp; TM5340 - Splashjet</title><table><tr><td>Download App</td></tr>"
	"<tr><td>Hi</td><td>Seller Name</td><td>,</td></tr><tr><td>I found your company on IndiaMART while searching for my requirement.</td></tr>"
	"<tr><td>Quantity</td><td>:</td><td>1 Piece</td></tr><tr><td>&nbsp;Call</td><td>&nbsp;Chat</td></tr>"
	"<tr><td>Regards,</td></tr><tr><td>Test Buyer</td></tr><tr><td>Click to call:</td></tr><tr><td>+91-9800000001</td></tr>"
	"<tr><td>Email: Not Provided</td></tr><tr><td>(Please call buyer,email not available)</td></tr>"
	"<tr><td>Rajkot, Gujarat, India</td></tr><tr><td>Additional details about me:</td></tr>"
	"<tr><td>Interested Products</td><td>:</td><td>Printing Ink</td></tr>"
	"<tr><td>Requirements till date</td><td>:</td><td>4</td></tr><tr><td>Member since</td><td>:</td><td>4 Months</td></tr></table>"
)

IM_MESSAGE_TEXT = """Business Enquiry for Sublinova Lm Ink
Download App
Hi
Seller Name
,
I received your company details from IndiaMART while searching for
Sublinova Lm Ink
.
Below are the requirement details :
Color: Cyan
Packaging Size: 100 ml
Printer Model: Epson L18050
Call
Chat
Below are the Buyer details :
Products of Interest: Silver Anklets
Requirements till now: 1
Buyer Searched for sublinova LM ink, Lm sublinova & Lm
Regards
TEST BUYER
Karnal, Haryana, India
Mobile:
+91-9800000002
"""

IM_PHONE_TEXT = """Business Enquiry for Slash Direct Ink
Hi
Seller Name
,
I found your company on IndiaMART while searching for Slash Direct Ink. I need
Slash Direct Ink
.
Below are my requirements:
Quantity: 70 Piece
Probable Order Value: Rs. 20,000 to 50,000
Call
Chat
Regards,
TEST CALLER
Click to call:
+91-9800000003
Email: Not Provided
(Please call buyer,email not available)
Indore, Madhya Pradesh, India
Additional details about me:
Interested Products: Baby Diapers, Electric Scooter, Hand Wash Concentrate
"""


class TestClassify(unittest.TestCase):
	def test_senders(self):
		self.assertEqual(ei.classify("mail@splashjet-ink.com"), "website")
		self.assertEqual(ei.classify("Splashjet <EMAIL@splashjet-ink.com>"), "website")
		self.assertEqual(ei.classify("vijay-3211915697-4546451-1@reply.indiamart.com"), "indiamart")
		self.assertEqual(ei.classify("message-3211943078-117319206-1@reply.indiamart.com"), "indiamart")

	def test_ignored(self):
		for s in (
			"buyleads+instantblalerts@indiamart.com",
			"someone@fmi.example",
			"someone@splashjet-ink.com",
			"info@mefu.example",
			"",
			None,
		):
			self.assertIsNone(ei.classify(s), s)


class TestWebsite(unittest.TestCase):
	def test_full_form(self):
		r = ei.parse_website(WEBSITE_TEXT)
		d = r["data"]
		self.assertEqual((r["source"], r["sub_source"], r["problems"]), ("Website", "Direct Enquiry", []))
		self.assertEqual(d["full_name"], "Test Person")
		self.assertEqual(d["email"], "test.person@example.com")
		self.assertEqual(d["phone"], "08884400000")
		self.assertEqual((d["city"], d["country"], d["product_of_interest"]), ("bangalore", "India", "008"))
		self.assertEqual(d["enquiry_message"], "Need Quote for 70ml and 500ml")
		self.assertEqual(d["page_url_enquiry_generated"], "https://splashjet-ink.com/products/7x-bulk-ink-solution-for-epson-008/")
		self.assertEqual((d["data_consent_to_response"], d["data_consent_to_market"]), (1, 1))
		self.assertEqual(d["consent_ip_address"], "203.0.113.9")
		self.assertTrue(d["consent_user_agent"].endswith("Safari/537.36"))
		self.assertEqual(str(r["when"]), "2026-12-21 11:58:00")

	def test_value_on_next_line_and_empty_fields(self):
		r = ei.parse_website(WEBSITE_NEW_PRODUCT)
		d = r["data"]
		self.assertEqual(d["email"], "test.person@example.com")
		self.assertEqual(d["enquiry_message"], "All colours 1 ltr price please")
		self.assertNotIn("product_of_interest", d)
		self.assertEqual((d["data_consent_to_response"], d["data_consent_to_market"]), (0, 0))
		self.assertEqual(str(r["when"]), "2026-12-21 23:13:00")

	def test_same_mail_same_ref_and_different_mail_different_ref(self):
		self.assertEqual(ei.parse_website(WEBSITE_TEXT)["ref"], ei.parse_website(WEBSITE_TEXT)["ref"])
		self.assertNotEqual(ei.parse_website(WEBSITE_TEXT)["ref"], ei.parse_website(WEBSITE_NEW_PRODUCT)["ref"])

	def test_no_contact_is_flagged_not_dropped(self):
		r = ei.parse_website("Name: Only Name\nCity: Pune\n---\nDate: December 21, 2026\nTime: 1:00 pm\n")
		self.assertEqual(r["data"]["full_name"], "Only Name")
		self.assertTrue(r["problems"])

	def test_not_a_form_mail(self):
		self.assertIsNone(ei.parse_website("Happy holidays everyone"))


class TestIndiamart(unittest.TestCase):
	SENDER = "buyer-3211915697-4546451-1@reply.indiamart.com"

	def test_html_enquiry(self):
		text = ei.html_to_text(IM_HTML)
		self.assertIn("Quantity: 1 Piece", text)
		r = ei.parse_indiamart(text, "Enquiry for Ink For Canon from Test via IndiaMART", self.SENDER)
		d = r["data"]
		self.assertEqual((r["source"], r["sub_source"], r["ref"], r["problems"]), ("Indiamart-Enquiry", "Direct Enquiry", "3211915697", []))
		self.assertEqual(d["full_name"], "Test Buyer")
		self.assertEqual(d["phone"], "+91-9800000001")
		self.assertNotIn("email", d)
		self.assertEqual((d["city"], d["state"], d["country"]), ("Rajkot", "Gujarat", "India"))
		self.assertEqual(d["product_of_interest"], "Ink For Canon IPF TM5250 & TM5340 - Splashjet")
		for line in ("Quantity: 1 Piece", "Interested Products: Printing Ink", "Member since: 4 Months"):
			self.assertIn(line, d["enquiry_message"])
		self.assertNotIn("Click to call", d["enquiry_message"])

	def test_message_layout(self):
		r = ei.parse_indiamart(IM_MESSAGE_TEXT, "Enquiry for Sublinova Lm Ink from TEST via IndiaMART", "message-3211943078-117319206-1@reply.indiamart.com")
		d = r["data"]
		self.assertEqual((r["ref"], r["problems"]), ("3211943078", []))
		self.assertEqual((d["full_name"], d["phone"]), ("TEST BUYER", "+91-9800000002"))
		self.assertEqual((d["city"], d["state"], d["country"]), ("Karnal", "Haryana", "India"))
		self.assertIn("Printer Model: Epson L18050", d["enquiry_message"])
		self.assertIn("Buyer searched for: sublinova LM ink, Lm sublinova & Lm", d["enquiry_message"])

	def test_phone_enquiry(self):
		r = ei.parse_indiamart(IM_PHONE_TEXT, "Slash Direct Ink Enquiry by Phone on 21-DEC-2026 at 03:46 PM", "vinit-3212009179-117319206-1@reply.indiamart.com")
		d = r["data"]
		self.assertEqual((r["sub_source"], r["ref"], r["problems"]), ("Call", "3212009179", []))
		self.assertEqual((d["full_name"], d["phone"], d["city"], d["state"]), ("TEST CALLER", "+91-9800000003", "Indore", "Madhya Pradesh"))
		self.assertEqual(d["product_of_interest"], "Slash Direct Ink")
		self.assertIn("Probable Order Value: Rs. 20,000 to 50,000", d["enquiry_message"])
		self.assertIn("\nQuantity: 70 Piece", d["enquiry_message"])
		self.assertNotIn("Below are my requirements", d["enquiry_message"])

	def test_buyer_email_when_given(self):
		text = IM_PHONE_TEXT.replace("Email: Not Provided", "Email: Buyer@Example.com")
		r = ei.parse_indiamart(text, "x Enquiry by Phone on y", self.SENDER)
		self.assertEqual(r["data"]["email"], "buyer@example.com")

	def test_no_phone_is_flagged_not_dropped(self):
		text = IM_PHONE_TEXT.replace("Click to call:\n+91-9800000003\n", "")
		r = ei.parse_indiamart(text, "x", self.SENDER)
		self.assertTrue(r["problems"])
		self.assertEqual(r["data"]["full_name"], "TEST CALLER")

	def test_junk_mail_is_not_parsed(self):
		self.assertIsNone(ei.parse_indiamart("Connect with buyers for Printing Ink", "Connect with Buyers", "x@indiamart.example"))


IM_COMPANY_HTML = (
	"<td>Business Enquiry for Test Ink</td><td>Regards</td><td>TEST OWNER</td>"
	"<td>Test photo lab, Jodhpur - 342001, Rajasthan, India</td><td>Mobile:</td><td>+91-9800000004</td>"
	"<td>Email:</td><td>owner@example.com</td><td>&#10003;</td>"
)

IM_SPACED_COLON_HTML = (
	"<td>Business Enquiry for Test Ink</td><td>Regards,</td><td>Test Buyer</td><td>Click to call:</td><td>+91-9800000005</td>"
	"<td>Email: Not Provided</td><td>(Please call buyer,email not available)</td><td>Murshidabad - 742305, West Bengal, India</td>"
	"<td>Additional details about me:</td><td>Requirements till date :</td><td>0</td><td>Member since :</td><td>This Month</td>"
)


class TestRealLayouts(unittest.TestCase):
	SENDER = "buyer-3211915697-4546451-1@reply.indiamart.com"

	def test_company_line_pincode_and_email_on_next_line(self):
		r = ei.parse_indiamart(ei.html_to_text(IM_COMPANY_HTML), "s", self.SENDER)
		d = r["data"]
		self.assertEqual(r["problems"], [])
		self.assertEqual((d["business_name"], d["city"], d["pincode"], d["state"], d["country"]), ("Test photo lab", "Jodhpur", "342001", "Rajasthan", "India"))
		self.assertEqual((d["email"], d["phone"], d["full_name"]), ("owner@example.com", "+91-9800000004", "TEST OWNER"))

	def test_pincode_in_city_and_label_with_space_before_colon(self):
		r = ei.parse_indiamart(ei.html_to_text(IM_SPACED_COLON_HTML), "s", self.SENDER)
		d = r["data"]
		self.assertEqual((d["city"], d["pincode"], d["state"]), ("Murshidabad", "742305", "West Bengal"))
		self.assertNotIn("business_name", d)
		self.assertIn("Requirements till date: 0", d["enquiry_message"])
		self.assertIn("Member since: This Month", d["enquiry_message"])


MISSED_CALL_TEXT = """Email Template V2
Dear Seller,
You missed a business call from Indiamart possibly due to :
Network Issues
Buyer disconnected the call
View Enquiry
Call Now
About the buyer
Name:
Test Caller
Caller Number:
9800000009
Location:
New Delhi, Delhi
Time of call:
05:39 PM
Company:
Test Traders
Never Miss Out On Buyer Call
Map more numbers to
your
PNS
"""


class TestMissedCall(unittest.TestCase):
	SUBJECT = "\u260e\ufe0f 500gm Bulk Ink Solut.. Enquiry awaiting you! Check Now!"

	def test_sender_is_recognised_and_promotions_are_not(self):
		self.assertEqual(ei.classify("call-support@indiamart.com"), "indiamart")
		self.assertIsNone(ei.classify("buyleads+instantblalerts@indiamart.com"))

	def test_fields(self):
		import datetime as dt

		r = ei.parse_mail("indiamart", "call-support@indiamart.com", self.SUBJECT, [MISSED_CALL_TEXT], received_on=dt.date(2026, 12, 22))
		d = r["data"]
		self.assertEqual((r["source"], r["sub_source"], r["problems"]), ("Indiamart-Enquiry", "Call", []))
		self.assertEqual((d["full_name"], d["phone"], d["business_name"]), ("Test Caller", "9800000009", "Test Traders"))
		self.assertEqual((d["city"], d["state"]), ("New Delhi", "Delhi"))
		self.assertNotIn("Never Miss", d["business_name"])
		self.assertIn("500gm Bulk Ink Solut..", d["enquiry_message"])
		self.assertIn("Missed IndiaMART call", d["enquiry_message"])
		self.assertEqual(str(r["when"]), "2026-12-22 17:39:00")

	def test_same_call_same_ref_other_day_other_ref(self):
		import datetime as dt

		a = ei.parse_mail("indiamart", "call-support@indiamart.com", self.SUBJECT, [MISSED_CALL_TEXT], received_on=dt.date(2026, 12, 22))
		b = ei.parse_mail("indiamart", "call-support@indiamart.com", self.SUBJECT, [MISSED_CALL_TEXT], received_on=dt.date(2026, 12, 22))
		c = ei.parse_mail("indiamart", "call-support@indiamart.com", self.SUBJECT, [MISSED_CALL_TEXT], received_on=dt.date(2026, 12, 23))
		self.assertEqual(a["ref"], b["ref"])
		self.assertNotEqual(a["ref"], c["ref"])

	def test_other_call_support_mail_is_not_parsed(self):
		self.assertIsNone(ei.parse_mail("indiamart", "call-support@indiamart.com", "News", ["Our newsletter"]))


HOME_FORM = """Product Interested In: Gi-76 Ink
Name: Test Visitor
Business Email: visitor@example.com
Phone Number: +977 9800000011

City: kathmandu
Country: Nepal


Message:
We need Gi 76 compatible ink sets.

-------------------------------------
Data Consent To Respond & Market: Consented: I agree to receive
product updates, offers, and marketing communications from Splashjet
via phone, email, SMS, WhatsApp or RCS regarding this enquiry.
-------------------------------------

Submitted From:
Home Page - Enquire Now Button
https://splashjet-ink.com
"""

CONTACT_FORM = """New Website Enquiry Received

-------------------------------------

Name: TEST OWNER
Business Email: owner@example.com
Phone Number: 9800000012
Company / Business Name: Test photography
City: Dhamtari
Country: India

Enquired About: General Inquiry

Message:
I Want To Pigment Ink For Epson SC6530E PLEASE CALL ME

-------------------------------------
Data Consent To Respond: Consented: I consent to Splashjet storing and
processing the information submitted to respond to my request.
Data Consent To Market: Consented: I agree to receive product updates,
offers, and marketing communications from Splashjet via phone, email,
SMS, WhatsApp or RCS regarding this enquiry.
-------------------------------------

Submitted from:
Splashjet Ink Website
"""

LANDING_FORM = """ Landing Page Enquiry - Ink for PRO-2100 Subject: Ink for PRO-2100 Name:
Test Lander Company Name: NA Country: India Number: +91 9800000013 Email:
lander@example.com Ready to Import?: No Message: NA Data Consent
To Market: Consented: I agree to receive product updates and offers from
Splashjet by WhatsApp, email, SMS or phone. I can opt out anytime. Privacy
Policy <https://splashjet-ink.com/privacy-policy/> -- This is a
notification that a contact form was submitted on your website
(Splashjet-lnk https://splashjet-ink.com).
"""


class TestVisitorAddressForms(unittest.TestCase):
	def test_classified_by_subject_not_sender(self):
		for subj in ("Website Enquiry \u2013 Gi-76 Ink", "Contact Form Enquiry \u2013 Dhamtari", "Landing Page Enquiry - Ink for PRO-2100"):
			self.assertEqual(ei.classify("anyone@gmail.com", subj), "website", subj)
		self.assertEqual(ei.classify("anyone@gmail.com", "Website\r\n Enquiry \u2013 folded subject"), "website")

	def test_replies_forwards_and_look_alikes_are_not_enquiries(self):
		for subj in ("Fwd: Website Enquiry \u2013 Gi-76 Ink", "RE: Website Enquiry \u2013 x", "FW: Contact Form Enquiry \u2013 x", "Website enquiries report", "Our website needs an enquiry form"):
			self.assertIsNone(ei.classify("anyone@gmail.com", subj), subj)
		# the old trusted senders still work, even for a Fwd: they are not originals
		self.assertEqual(ei.classify("mail@splashjet-ink.com", "New Product Enquiry"), "website")
		self.assertIsNone(ei.classify("mail@splashjet-ink.com", "Fwd: New Product Enquiry"))

	def test_home_page_form(self):
		r = ei.parse_mail("website", "v@gmail.com", "Website Enquiry \u2013 Gi-76 Ink", [HOME_FORM], received_on="2026-12-23")
		d = r["data"]
		self.assertEqual((r["source"], r["sub_source"], r["problems"]), ("Website", "Direct Enquiry", []))
		self.assertEqual((d["full_name"], d["email"], d["phone"]), ("Test Visitor", "visitor@example.com", "+9779800000011"))
		self.assertEqual((d["city"], d["country"], d["product_of_interest"]), ("kathmandu", "Nepal", "Gi-76 Ink"))
		self.assertTrue(d["enquiry_message"].startswith("We need Gi 76 compatible ink sets."))
		self.assertIn("Form: Home Page - Enquire Now Button", d["enquiry_message"])
		self.assertEqual(d["page_url_enquiry_generated"], "https://splashjet-ink.com")
		self.assertEqual((d["data_consent_to_response"], d["data_consent_to_market"]), (1, 1))

	def test_contact_form(self):
		r = ei.parse_mail("website", "v@gmail.com", "Contact Form Enquiry \u2013 Dhamtari", [CONTACT_FORM], received_on="2026-12-23")
		d = r["data"]
		self.assertEqual(r["problems"], [])
		self.assertEqual((d["full_name"], d["business_name"], d["city"], d["country"]), ("TEST OWNER", "Test photography", "Dhamtari", "India"))
		self.assertNotIn("product_of_interest", d)
		self.assertIn("Pigment Ink For Epson SC6530E", d["enquiry_message"])
		self.assertIn("Enquired about: General Inquiry", d["enquiry_message"])
		self.assertEqual((d["data_consent_to_response"], d["data_consent_to_market"]), (1, 1))

	def test_landing_page_form_flattened_in_one_paragraph(self):
		r = ei.parse_mail("website", "v@gmail.com", "Landing Page Enquiry - Ink for PRO-2100", [LANDING_FORM], received_on="2026-12-18")
		d = r["data"]
		self.assertEqual(r["problems"], [])
		self.assertEqual((d["full_name"], d["email"], d["phone"], d["country"]), ("Test Lander", "lander@example.com", "+919800000013", "India"))
		self.assertEqual(d["product_of_interest"], "Ink for PRO-2100")
		self.assertNotIn("business_name", d)  # "NA" is not a company
		self.assertIn("Ready to import: No", d["enquiry_message"])
		self.assertNotIn("Message: NA", d["enquiry_message"])
		self.assertEqual((d["data_consent_to_response"], d["data_consent_to_market"]), (0, 1))

	def test_same_submission_same_ref_different_day_different_ref(self):
		a = ei.parse_mail("website", "v@gmail.com", "Website Enquiry \u2013 x", [HOME_FORM], received_on="2026-12-23")
		b = ei.parse_mail("website", "v@gmail.com", "Website Enquiry \u2013 x", [HOME_FORM], received_on="2026-12-23")
		c = ei.parse_mail("website", "v@gmail.com", "Website Enquiry \u2013 x", [HOME_FORM], received_on="2026-12-24")
		self.assertEqual(a["ref"], b["ref"])
		self.assertNotEqual(a["ref"], c["ref"])

	def test_a_mail_with_that_subject_but_no_form_is_not_parsed(self):
		self.assertIsNone(ei.parse_mail("website", "spam@x.com", "Website Enquiry \u2013 SEO offer", ["Hello, we can rank your website #1"]))


EXPORT_ORIGINAL = """Business Enquiry for DTF Ink for Epson Printers
Download App
Hi
Seller Name
,
I found your company on IndiaMART while searching for my requirement.
Below are my requirements:
Quantity: 5 Piece
Call
Chat
Regards,
Test Exporter
Test Exporter
Click to call:
+975-17000000
Email: Not Provided
(Please call buyer,email not available)
Bhutan
Additional details about me:
Requirements till date: 0
Member since: This Month
"""

BUYER_MESSAGE = """Dear Seller Name,
You have a new message from
Test Buyer
,
Test Traders
regarding
1 L Black Dtf Printing Ink
Hi, what is the price for 100 Bottle of 1 L Black Dtf Printing Ink?
Dec 11, 8:17 pm
Call
Chat
Regards,
Test Buyer
Kolkata
+91-9800000021
\U0001F4E7
buyer@example.com
Original Requirements
Quantity: 100 Bottle
Product Name: 1 L Black Dtf Printing Ink
Probable Order Value: Rs. 1,55,000 - 1,60,000
Description: I am interested in buying 1 L Black Dtf Printing Ink.
Kindly send me price and other details.
Note: Reply to this mail will be delivered to the email id (
buyer@example.com
) and will also be visible in your messages section on IndiaMART.
Happy to Help: 096-9696-9696
"""


class TestExportAndBuyerMessages(unittest.TestCase):
	SENDER = "buyer-895092604-117319206-1@reply.indiamart.com"

	def test_re_prefix_from_indiamart_is_a_real_buyer_message(self):
		for subj in ("Re: Buyer Details for DTF Ink", "Re: Enquiry for X from Y via IndiaMART", "Re: Export Enquiry for X"):
			self.assertEqual(ei.classify(self.SENDER, subj), "indiamart", subj)
		self.assertIsNone(ei.classify("someone@gmail.com", "Re: Enquiry for X"))

	def test_buyer_message_fields(self):
		import datetime as dt

		r = ei.parse_mail("indiamart", self.SENDER, "Re: Buyer Details for 1 L Black Dtf Printing Ink", [BUYER_MESSAGE], received_on=dt.date(2026, 12, 11))
		d = r["data"]
		self.assertEqual((r["source"], r["sub_source"], r["problems"]), ("Indiamart-Enquiry", "Direct Enquiry", []))
		self.assertEqual((d["full_name"], d["business_name"], d["phone"], d["email"], d["city"]), ("Test Buyer", "Test Traders", "+91-9800000021", "buyer@example.com", "Kolkata"))
		self.assertEqual(d["product_of_interest"], "1 L Black Dtf Printing Ink")
		self.assertIn("Buyer wrote: Hi, what is the price for 100 Bottle", d["enquiry_message"])
		self.assertIn("Quantity: 100 Bottle", d["enquiry_message"])
		self.assertIn("Description: I am interested in buying 1 L Black Dtf Printing Ink. Kindly send me price and other details.", d["enquiry_message"])
		self.assertNotIn("Note:", d["enquiry_message"])
		self.assertEqual(str(r["when"]), "2026-12-11 20:17:00")

	def test_same_message_same_ref_a_new_message_gets_its_own(self):
		a = ei.parse_mail("indiamart", self.SENDER, "Re: x", [BUYER_MESSAGE])
		b = ei.parse_mail("indiamart", self.SENDER, "Re: x", [BUYER_MESSAGE])
		c = ei.parse_mail("indiamart", self.SENDER, "Re: x", [BUYER_MESSAGE.replace("what is the price", "can you ship")])
		self.assertEqual(a["ref"], b["ref"])
		self.assertNotEqual(a["ref"], c["ref"])

	def test_country_only_location_of_an_export_buyer(self):
		r = ei.parse_indiamart(EXPORT_ORIGINAL, "Export Enquiry for DTF Ink for Epson Printers from Test", "test-3213000001-117319206-1@reply.indiamart.com")
		d = r["data"]
		self.assertEqual(r["problems"], [])
		self.assertEqual((d["full_name"], d["phone"], d["city"]), ("Test Exporter", "+975-17000000", "Bhutan"))
		self.assertNotIn("state", d)
		self.assertNotIn("email", d)


class TestParseMail(unittest.TestCase):
	def test_prefers_the_version_that_parses_cleanly(self):
		junk = "Dear%20%7B%7B.toname%7D%7D%2C%0A%0A%7B%7B.mail_header_line_plain_text%7D%7D"
		r = ei.parse_mail("indiamart", "a-3211915697-1-1@reply.indiamart.com", "s", [junk, ei.html_to_text(IM_HTML)])
		self.assertEqual(r["problems"], [])
		self.assertEqual(r["data"]["phone"], "+91-9800000001")

	def test_nothing_readable(self):
		self.assertIsNone(ei.parse_mail("website", "mail@splashjet-ink.com", "s", [None, ""]))


if __name__ == "__main__":
	unittest.main()
