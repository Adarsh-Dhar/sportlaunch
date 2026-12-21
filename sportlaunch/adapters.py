"""Demo and live adapters. Agents and tools are identical; only this layer changes."""
import base64, json, os, re, ssl, urllib.parse, urllib.request, uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parseaddr

from .policy import Blocked

try:
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL_CTX = ssl.create_default_context()


def _http_json(url, data=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
        return json.loads(resp.read().decode())


def _strip_html(html):
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


class Simulator:
    """Fictional organisations with a scripted rejection, decline and cancellation."""
    simulated = True

    def __init__(self, store):
        self.store = store

    def search(self, category, city):
        names = {"school": ["Demo Public School", "Demo Municipal School"], "ngo": ["Demo Child Trust", "Demo Youth NGO"],
                 "venue": ["Demo Ground North", "Demo Ground River"], "sponsor": ["Example Steel CSR", "Example Sports Foundation"],
                 "coach": ["Demo Coach A", "Demo Coach B"], "umpire": ["Demo Umpire A", "Demo Umpire B"],
                 "medical": ["Demo First Aid Unit", "Demo Ambulance Service"], "supplier": ["Demo Sports Supplies", "Demo Kit House"],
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
            text = f"Quote: INR 18000 for the listed {context.get('sport', 'sports')} kit."
        elif kind == "medical":
            text = "Quote: INR 3000 per match day for a first aid team."
        else:
            text = "Yes, we are available and interested."
        self.store.add("event", source=to, text=text, task=context.get("task", ""),
                       contact=context.get("contact", ""), handled=False, simulated=True)
        return {}

    def poll(self):
        return self.store.find("event", handled=False)

    def web_search(self, query):
        return [{"title": f"Simulated result for {query}", "url": "https://example.org"}]

    def find_contact_emails(self, organisation):
        return [{"email": "info@example.org", "url": "https://example.org", "simulated": True}]

    def weather(self, city, date):
        return {"city": city, "date": date, "alerts": [], "max_temp_c": 31, "rain_probability": 10,
                "note": "simulated forecast", "simulated": True, "source": "simulator",
                "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def notify(self, to, subject, body):
        """Simulated emergency notification: recorded, not really sent."""
        self.store.add("notification", to=to, subject=subject, body=body, simulated=True)
        print(f"\n!!! SIMULATED EMERGENCY NOTIFICATION to {to}: {subject}\n{body}\n")
        return {"channel": "simulated", "ok": True}


class Live:
    """Real email through the Gmail API (OAuth), weather via Open-Meteo, medical
    discovery via OpenStreetMap. Outbound mail still requires campaign approval."""
    simulated = False

    def __init__(self, store):
        self.store = store
        self._service = None
        self._email = None
        raw = os.environ.get("ALLOWED_RECIPIENTS", "")
        self.allowed = {a.strip().lower() for a in raw.split(",") if a.strip()}

    # -- Gmail API ---------------------------------------------------------
    def _gmail(self):
        if self._service is None:
            from . import gmail
            self._service = gmail.build_service()
        return self._service

    def _me(self):
        if self._email is None:
            self._email = self._gmail().users().getProfile(userId="me").execute().get("emailAddress", "").lower()
        return self._email

    def search(self, category, city):
        """Live discovery via OpenStreetMap: medical, venues and schools."""
        if category not in ("medical", "venue", "school"):
            raise Blocked("Live discovery covers medical, venue and school. "
                          "Use web_search for other organisations, or ask the human to add contacts.")
        place = _http_json("https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
            {"q": city, "format": "json", "limit": 1}),
            headers={"User-Agent": "sportlaunch/1.0"})
        if not place:
            raise Blocked(f"Could not locate {city}.")
        lat, lon = float(place[0]["lat"]), float(place[0]["lon"])
        tags = {"medical": 'amenity~"clinic|doctors|hospital"',
                "venue": 'leisure~"pitch|sports_centre|stadium"',
                "school": 'amenity=school'}[category]
        query = f'[out:json][timeout:25];(node[{tags}](around:20000,{lat},{lon});way[{tags}](around:20000,{lat},{lon}););out center;'
        data = urllib.parse.urlencode({"data": query}).encode()
        result = None
        for endpoint in ("https://overpass.kumi.systems/api/interpreter",
                         "https://overpass-api.de/api/interpreter",
                         "https://overpass.private.coffee/api/interpreter"):
            try:
                result = _http_json(endpoint, data=data, headers={"User-Agent": "sportlaunch/1.0"}, timeout=90)
                break
            except Exception:
                continue
        if result is None:
            raise Blocked("Place search service is unavailable; try again later or use web_search.")
        out = []
        for el in result.get("elements", []):
            tags = el.get("tags", {})
            name = tags.get("name")
            if name:
                out.append({"name": name, "city": city, "category": category,
                            "lat": el.get("lat") or el.get("center", {}).get("lat"),
                            "lon": el.get("lon") or el.get("center", {}).get("lon")})
        return out

    def web_search(self, query):
        """DuckDuckGo HTML search; no API key required."""
        data = urllib.parse.urlencode({"q": query}).encode()
        req = urllib.request.Request("https://lite.duckduckgo.com/lite/", data=data,
                                     headers={"User-Agent": "Mozilla/5.0 (sportlaunch/1.0)"})
        with urllib.request.urlopen(req, timeout=20, context=_SSL_CTX) as resp:
            html = resp.read().decode(errors="replace")
        anchors = re.findall(r"<a\b[^>]*>.*?</a>", html, re.S)
        links = []
        for a in anchors:
            if "result-link" not in a:
                continue
            href = re.search(r'href="([^"]+)"', a)
            if href:
                links.append((href.group(1), re.sub(r"<[^>]+>", "", a.split(">", 1)[-1])))
        snippets = re.findall(r"class='result-snippet'[^>]*>(.*?)</td>", html, re.S)
        out = []
        for i, (link, title) in enumerate(links[:8]):
            snip = re.sub(r"<[^>]+>", "", snippets[i] if i < len(snippets) else "")
            out.append({"title": re.sub(r"<[^>]+>", "", title).strip(), "url": link,
                        "snippet": re.sub(r"\s+", " ", snip).strip()})
        if not out:
            raise Blocked("Web search returned no results.")
        return out

    _EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    _EMAIL_JUNK = ("example.", "sentry", "wixpress", "@2x", "@3x", ".png", ".jpg", ".webp",
                   "u003e", "domain.com", "email.com", "yourdomain")

    def _fetch_text(self, url, limit=300_000):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (sportlaunch/1.0)"})
        with urllib.request.urlopen(req, timeout=15, context=_SSL_CTX) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read(limit)
        if "html" not in ctype and "text" not in ctype:
            return ""
        return _strip_html(raw.decode(errors="replace"))

    def find_contact_emails(self, organisation):
        """Search for the organisation, fetch likely contact pages, extract emails."""
        try:
            results = self.web_search(f'"{organisation}" contact email')[:4]
        except Blocked:
            results = self.web_search(f"{organisation} contact us")[:4]
        found = {}
        for r in results:
            url = r.get("url", "")
            if not url.startswith("http"):
                continue
            try:
                text = self._fetch_text(url)
            except Exception:
                continue
            for m in self._EMAIL_RE.findall(text + " " + r.get("snippet", "")):
                email = m.strip(".,;:()[]").lower()
                if any(j in email for j in self._EMAIL_JUNK):
                    continue
                found.setdefault(email, url)
            if len(found) >= 5:
                break
        return [{"email": e, "url": u} for e, u in list(found.items())[:5]]

    def weather(self, city, date):
        """Open-Meteo forecast (or archive for past dates). Labelled with source and time."""
        place = _http_json("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
            {"name": city, "count": 1, "language": "en", "format": "json"}))
        if not place.get("results"):
            raise Blocked(f"Could not locate {city} for weather.")
        g = place["results"][0]
        lat, lon = g["latitude"], g["longitude"]
        today = datetime.now(timezone.utc).date()
        archive = date < today.isoformat()
        horizon = (today + timedelta(days=15)).isoformat()  # forecast_days=16 incl. today
        if not archive and date > horizon:
            return {"city": city, "date": date, "alerts": ["beyond_forecast_window"],
                    "note": "Date is outside the reliable forecast window; a recheck close to the event is required.",
                    "simulated": False, "source": "open-meteo", "beyond_forecast": True,
                    "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        base = "https://archive-api.open-meteo.com/v1/archive" if archive else "https://api.open-meteo.com/v1/forecast"
        params = {"latitude": lat, "longitude": lon, "daily": "temperature_2m_max,precipitation_probability_max",
                  "timezone": "auto", "start_date": date, "end_date": date}
        fc = _http_json(base + "?" + urllib.parse.urlencode(params))
        daily = fc.get("daily", {})
        times = daily.get("time", [])
        if date not in times:
            return {"city": city, "date": date, "alerts": ["beyond_forecast_window"],
                    "note": "Date is outside the reliable forecast window; a recheck close to the event is required.",
                    "simulated": False, "source": "open-meteo", "beyond_forecast": True,
                    "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        i = times.index(date)
        temp = (daily.get("temperature_2m_max") or [None])[i]
        rain = (daily.get("precipitation_probability_max") or [None])[i]
        alerts = []
        if temp is not None and temp >= 35:
            alerts.append("heat_warning")
        if rain is not None and rain >= 50:
            alerts.append("rain_risk")
        alerts.append("lightning_data_unavailable")   # Open-Meteo has no lightning feed
        return {"city": city, "date": date, "alerts": alerts, "max_temp_c": temp,
                "rain_probability": rain, "note": "forecast; recheck close to the event",
                "simulated": False, "source": "open-meteo", "beyond_forecast": False,
                "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def send(self, to, subject, body, context):
        """Send via users.messages.send. Returns Gmail/thread/RFC ids for correlation."""
        to_l = to.lower()
        if not self.allowed:
            raise Blocked("Live mode requires ALLOWED_RECIPIENTS to be set explicitly.")
        if to_l not in self.allowed:
            raise Blocked(f"{to} is not in ALLOWED_RECIPIENTS")
        return self._send(to, subject, body, context)

    def _send(self, to, subject, body, context):
        tag = context.get("task", "")
        rfc_id = f"<{uuid.uuid4().hex}@sportlaunch>"
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self._me(), to, f"{subject} [SL:{tag}]"
        msg["Message-ID"] = rfc_id
        msg.set_content(body)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        resp = self._gmail().users().messages().send(
            userId="me", body={"raw": raw}).execute()
        return {"gmail_message_id": resp.get("id"), "gmail_thread_id": resp.get("threadId"),
                "rfc_message_id": rfc_id,
                "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    def _header(self, headers, name):
        for h in headers:
            if h["name"].lower() == name.lower():
                return h["value"]
        return ""

    def _body_text(self, payload):
        plain, html = None, None
        parts = payload.get("parts") or [payload]
        for p in parts:
            data = (p.get("body") or {}).get("data")
            if not data:
                continue
            text = base64.urlsafe_b64decode(data).decode(errors="replace")
            if p.get("mimeType") == "text/plain" and plain is None:
                plain = text
            elif p.get("mimeType") == "text/html" and html is None:
                html = text
        return (plain if plain is not None else _strip_html(html or ""))[:4000]

    def _sync_messages(self):
        """All message ids after the stored historyId cursor (full resync on 404)."""
        svc = self._gmail()
        sync = self.store.get("gmail-sync") or self.store.add("gmail-sync", id="gmail-sync", history_id="")
        ids = []
        cursor = sync.get("history_id")
        if cursor:
            try:
                page = svc.users().history().list(
                    userId="me", startHistoryId=cursor, historyTypes=["messageAdded"]).execute()
                for h in page.get("history", []):
                    for m in h.get("messagesAdded", []):
                        ids.append(m["message"]["id"])
                token = page.get("nextPageToken")
                while token:
                    page = svc.users().history().list(
                        userId="me", startHistoryId=cursor, historyTypes=["messageAdded"],
                        pageToken=token).execute()
                    for h in page.get("history", []):
                        for m in h.get("messagesAdded", []):
                            ids.append(m["message"]["id"])
                    token = page.get("nextPageToken")
                new_cursor = page.get("historyId", cursor)
            except Exception:
                ids, new_cursor = [], ""
        if not cursor or not ids and new_cursor == "":
            # First run or cursor expired: pick up recent tagged mail; dedupe prevents repeats.
            page = svc.users().messages().list(userId="me", q='subject:"[SL:"', maxResults=100).execute()
            ids = [m["id"] for m in page.get("messages", [])]
            profile = svc.users().getProfile(userId="me").execute()
            new_cursor = profile.get("historyId", cursor)
        self.store.update("gmail-sync", history_id=new_cursor or cursor)
        return ids

    def poll(self):
        """Import new replies as events. Each Gmail message is processed once."""
        svc = self._gmail()
        me = self._me()
        for mid in self._sync_messages():
            marker = f"gmail-{mid}"
            if self.store.get(marker):
                continue
            try:
                msg = svc.users().messages().get(userId="me", id=mid, format="full").execute()
            except Exception:
                self.store.add("gmail_msg", id=marker, skipped="unavailable")   # deleted/inaccessible
                continue
            self.store.add("gmail_msg", id=marker, thread_id=msg.get("threadId"))
            payload = msg.get("payload", {})
            headers = payload.get("headers", [])
            sender = parseaddr(self._header(headers, "From"))[1].lower()
            subject = self._header(headers, "Subject")
            thread_id = msg.get("threadId")
            if sender == me:
                continue
            # Relevant if the subject carries our tag or the thread matches a message we sent.
            tagged = "[SL:" in subject
            threaded = bool(thread_id) and bool(self.store.find("interaction", direction="out",
                                                                 gmail_thread_id=thread_id))
            if not tagged and not threaded:
                continue
            auto = bool(self._header(headers, "Auto-Submitted") not in ("", "no")
                        or self._header(headers, "Precedence").lower() in ("bulk", "junk", "auto_reply")
                        or "mailer-daemon" in sender or "postmaster" in sender)
            task = subject.split("[SL:")[-1].split("]")[0] if "[SL:" in subject else ""
            in_reply_to = self._header(headers, "In-Reply-To")
            references = self._header(headers, "References")
            self.store.add("event", source=sender, text=self._body_text(payload), task=task,
                           contact="", thread_id=thread_id,
                           in_reply_to=in_reply_to, references=references,
                           gmail_message_id=mid, auto=auto, handled=False, simulated=False)
        return self.store.find("event", handled=False)

    def notify(self, to, subject, body):
        """Urgent emergency notification over the approved email channel, plus SMS webhook."""
        deliveries = []
        try:
            # Emergency alerts bypass ALLOWED_RECIPIENTS: destinations are pre-authorised
            # event leads (designate_event_lead is human-only, tier 4).
            self._send(to, f"[URGENT] {subject}", body, {"task": "ALERT", "category": "safety"})
            deliveries.append({"channel": "email", "ok": True})
        except Exception as exc:
            deliveries.append({"channel": "email", "ok": False, "error": str(exc)})
        hook = os.environ.get("EMERGENCY_SMS_WEBHOOK", "")
        if hook:
            try:
                _http_json(hook, data=json.dumps({"to": to, "subject": subject, "body": body}).encode(),
                           headers={"Content-Type": "application/json"})
                deliveries.append({"channel": "sms", "ok": True})
            except Exception as exc:
                deliveries.append({"channel": "sms", "ok": False, "error": str(exc)})
        if not any(d["ok"] for d in deliveries):
            raise Blocked("All emergency notification channels failed.")
        return deliveries
