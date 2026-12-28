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
