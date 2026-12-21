"""Demo and live adapters. Agents and tools are identical; only this layer changes."""
import email, imaplib, os, smtplib, uuid
from email.message import EmailMessage

from .policy import Blocked


class Simulator:
    """Fictional organisations with a scripted rejection, decline and cancellation."""
    simulated = True

    def __init__(self, store):
        self.store = store

    def search(self, category, city):
        names = {"school": ["Demo Public School", "Demo Municipal School"], "ngo": ["Demo Child Trust", "Demo Youth NGO"],
                 "venue": ["Demo Ground North", "Demo Ground River"], "sponsor": ["Example Steel CSR", "Example Sports Foundation"],
                 "coach": ["Demo Coach A", "Demo Coach B"], "umpire": ["Demo Umpire A", "Demo Umpire B"],
                 "medical": ["Demo First Aid Unit"], "supplier": ["Demo Cricket Supplies", "Demo Kit House"],
                 "volunteer": ["Demo Volunteer Group"]}
        if category not in names:
            raise Blocked(f"category must be one of {sorted(names)}")
        return [{"name": n, "city": city, "category": category} for n in names[category]]

    def send(self, to, subject, body, context):
        """Queue a scripted reply to the message just sent."""
        kind, name = context.get("category", ""), context.get("name", "")
        if subject == "Booking request":
            text = "Your booking is confirmed."
        elif kind == "venue":
            text = ("Sorry, the ground is unavailable on that date." if "North" in name
                    else "We can offer the ground for INR 12000 per day, subject to confirmation.")
        elif kind == "sponsor":
            text = ("We must decline this year." if "Steel" in name
                    else "We are interested in supporting. Please share next steps.")
        elif kind == "supplier":
            text = "Quote: INR 18000 for the listed cricket kit."
        elif kind == "medical":
            text = "Quote: INR 3000 per match day for a first aid team."
        else:
            text = "Yes, we are available and interested."
        self.store.add("event", source=to, text=text, task=context.get("task", ""),
                       contact=context.get("contact", ""), handled=False, simulated=True)

    def poll(self):
        return self.store.find("event", handled=False)

    def weather(self, city, date):
        return {"city": city, "date": date, "alerts": [], "note": "simulated forecast"}


class Live:
    """Real email through Gmail, only to addresses you list in ALLOWED_RECIPIENTS."""
    simulated = False

    def __init__(self, store):
        self.store = store
        self.user = os.environ["GMAIL_ADDRESS"]
        self.password = os.environ["GMAIL_APP_PASSWORD"]
        self.allowed = {a.strip().lower() for a in os.environ["ALLOWED_RECIPIENTS"].split(",")}

    def search(self, category, city):
        raise Blocked("Live discovery is not connected. A human can add contacts with `add-contact`.")

    def weather(self, city, date):
        raise Blocked("Live weather is not connected. A human must check.")

    def send(self, to, subject, body, context):
        if to.lower() not in self.allowed:
            raise Blocked(f"{to} is not in ALLOWED_RECIPIENTS")
        msg = EmailMessage()
        tag = context.get("task", "")
        msg["From"], msg["To"], msg["Subject"] = self.user, to, f"{subject} [SL:{tag}]"
        msg["Message-ID"] = f"<{uuid.uuid4().hex}@sportlaunch>"
        msg.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
            smtp.login(self.user, self.password)
            smtp.send_message(msg)

    def poll(self):
        with imaplib.IMAP4_SSL("imap.gmail.com") as box:
            box.login(self.user, self.password)
            box.select("INBOX", readonly=True)
            _, ids = box.search(None, '(SUBJECT "[SL:")')
            for num in ids[0].split()[-20:]:
                _, data = box.fetch(num, "(RFC822)")
                m = email.message_from_bytes(data[0][1])
                sender = email.utils.parseaddr(m["From"])[1].lower()
                eid = f"event-{uuid.uuid5(uuid.NAMESPACE_URL, m['Message-ID'] or str(num)).hex[:12]}"
                if sender not in self.allowed or (m["Message-ID"] or "").endswith("@sportlaunch>") or self.store.get(eid):
                    continue
                part = next((p for p in m.walk() if p.get_content_type() == "text/plain"), None)
                text = part.get_payload(decode=True).decode(errors="replace")[:2000] if part else ""
                task = m["Subject"].split("[SL:")[-1].split("]")[0]
                self.store.add("event", id=eid, source=sender, text=text, task=task, handled=False, simulated=False)
        return self.store.find("event", handled=False)
