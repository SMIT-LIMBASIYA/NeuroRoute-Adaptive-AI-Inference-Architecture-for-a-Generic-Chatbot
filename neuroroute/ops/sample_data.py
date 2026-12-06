"""Small example knowledge base and user database for the offline demo and tests.

Replace with your organization's documents (``POST /admin/documents``) and PostgreSQL tables.
"""

from __future__ import annotations

import sqlite3

from ..steps.step4_context.retrieval import Document
from .spike import FAQ

KNOWLEDGE_BASE: list[Document] = [
    # Short version of docs/kb/01_company_general.md, so the offline demo can answer "what is the company name?".
    Document("company-profile", "The name of the company (organization) is NeuroRoute Collective, operating as NeuroRoute. "
             "NeuroRoute was founded in March 2019 in Austin, Texas, by Aarav Mehta, Maya Lin and Dr. Elena Rostova. "
             "Its headquarters is at 420 Innovation Way, Suite 600, Austin, Texas.", "general"),
    # Short version of the "Top 5 Member Policies at a Glance" section of docs/kb/02_policies.md.
    Document("policy-overview", "NeuroRoute's top five member policies (the main policies every member should know) "
             "are Membership Pause, Event Ticket Refunds & Transfers, Privacy & Personal Data, the Code of Conduct, "
             "and Acceptable Use. In short: members can pause for up to three months a year, tickets are refundable "
             "up to fourteen days before an event, personal data is never sold, harassment and discrimination are "
             "prohibited, and accounts must not be shared or misused.", "policies"),
    Document("policy-leave", "Under the membership pause policy, members can pause their membership for up to "
             "three months per year. "
             "A pause request must be submitted at least seven days before the pause starts. "
             "Fees are not charged while a membership is paused.", "policies"),
    Document("policy-refund", "Under the refund policy, members who cancel at least fourteen days before "
             "the event get a full refund. "
             "Within fourteen days, tickets can be transferred to another member but not refunded. "
             "Refunds are paid to the original payment method within ten working days.", "policies"),
    Document("policy-conduct", "The code of conduct prohibits harassment, discrimination and abusive language. "
             "Complaints are reviewed by the conduct committee within five working days. "
             "Members can appeal a committee decision once, in writing, within thirty days.", "legal"),
    Document("policy-privacy", "Under the privacy policy, personal data is used only to run memberships and events. "
             "Members can request a copy of their data from the support team at any time.", "policies"),
    Document("events-summit", "The Annual Summit takes place on 14 March at the City Convention Centre. "
             "Doors open at 8:30 and the opening keynote starts at 9:30. "
             "Registration closes on 7 March. Lunch is included for registered attendees.", "events"),
    Document("events-workshops", "Monthly workshops run on the first Saturday of each month from 10:00 to 13:00. "
             "Workshops are free for members and cost 15 dollars for non-members. "
             "Seats are limited to forty people per workshop.", "events"),
    Document("onboarding-start", "New members receive a welcome email with a link to set up their account. "
             "Orientation sessions run every Monday at 18:00 online. "
             "During the first week, new members should complete their profile and choose interest groups.", "onboarding"),
    Document("support-contact", "The support team answers questions Monday to Friday from 9:00 to 17:00. "
             "Support tickets usually receive a first reply within one working day.", "support"),
    Document("staff-escalation", "Staff only: escalate unresolved complaints to the operations manager "
             "after two working days.", "support", visibility="staff"),
]

EVENT_FAQS: list[FAQ] = [
    FAQ("When is the Annual Summit?", "The Annual Summit is on 14 March at the City Convention Centre; "
        "doors open at 8:30.", "events", ("events-summit",)),
    FAQ("When does Summit registration close?", "Registration for the Annual Summit closes on 7 March.",
        "events", ("events-summit",)),
]


def create_demo_database() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript("""
    CREATE TABLE users (id TEXT PRIMARY KEY, full_name TEXT, email TEXT, member_type TEXT, joined_on TEXT);
    CREATE TABLE events (id INTEGER PRIMARY KEY, name TEXT, event_date TEXT);
    CREATE TABLE event_registrations (user_id TEXT, event_id INTEGER, status TEXT);
    CREATE TABLE support_tickets (id INTEGER PRIMARY KEY, user_id TEXT, subject TEXT, status TEXT, updated_at TEXT);

    INSERT INTO users VALUES ('u1', 'Asha Patel', 'asha@example.org', 'full', '2024-02-11'),
                             ('u2', 'Ravi Shah', 'ravi@example.org', 'associate', '2025-06-03');
    INSERT INTO events VALUES (1, 'Annual Summit', '2027-03-14'), (2, 'April Workshop', '2027-04-03');
    INSERT INTO event_registrations VALUES ('u1', 1, 'confirmed'), ('u1', 2, 'waitlisted'), ('u2', 2, 'confirmed');
    INSERT INTO support_tickets VALUES (101, 'u1', 'Refund for workshop', 'open', '2026-11-28'),
                                       (102, 'u2', 'Login problem', 'closed', '2026-10-02');
    """)
    return conn
