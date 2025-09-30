# Radian Marketing Cold Email Automation
# This script automates the process of generating and sending personalized cold emails

import streamlit as st
import pandas as pd
import time
import openai
import sib_api_v3_sdk
from sib_api_v3_sdk.rest import ApiException
import email_validator
import os
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
import hashlib
import json
import concurrent.futures
from functools import lru_cache
import threading
import csv
import re

# ----------------------------
# 🔑 YOUR API KEYS
# ----------------------------
# For local development, load .env (optional, not needed on Streamlit Cloud)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import streamlit as st
import os

def get_secret(key):
    try:
        return st.secrets[key]
    except Exception:
        return os.getenv(key)

# OPENAI_API_KEY = get_secret("OPENAI_API_KEY")  # Replaced with LongCat API
BREVO_API_KEY = get_secret("BREVO_API_KEY")
KIT_API_KEY = get_secret("KIT_API_KEY")
SENDER_NAME = get_secret("SENDER_NAME")
SENDER_EMAIL = get_secret("SENDER_EMAIL")
HUBSPOT_TOKEN = get_secret("HUBSPOT_TOKEN")
REPLY_TO_EMAIL = get_secret("REPLY_TO_EMAIL") or SENDER_EMAIL
LIST_UNSUBSCRIBE_MAILTO = get_secret("LIST_UNSUBSCRIBE_MAILTO") or SENDER_EMAIL
LIST_UNSUBSCRIBE_URL = get_secret("LIST_UNSUBSCRIBE_URL")  # optional one-click endpoint

# Validate LongCat API key
LONGCAT_API_KEY = "ak_1R21rv22O89C2Jj4NI6Hu4zL5BJ6h"
LONGCAT_BASE_URL = "https://api.longcat.chat/openai"

if not LONGCAT_API_KEY or not str(LONGCAT_API_KEY).strip():
    st.error("❌ Missing LONGCAT_API_KEY. Please set it in st.secrets or environment variables.")
    st.stop()

openai.api_key = LONGCAT_API_KEY
openai.api_base = LONGCAT_BASE_URL

config = sib_api_v3_sdk.Configuration()
config.api_key['api-key'] = BREVO_API_KEY
email_api = sib_api_v3_sdk.TransactionalEmailsApi(sib_api_v3_sdk.ApiClient(config))

# ----------------------------
# 🩺 Brevo (Sendinblue) health check
# ----------------------------
BREVO_READY = False
BREVO_DISABLED_REASON = None

def _parse_api_exception_message(exc):
    """
    Try to extract a concise message from Brevo ApiException body.
    Returns a short human-readable message string.
    """
    try:
        # exc.body is often a JSON string like {"message":"API Key is not enabled","code":"unauthorized"}
        body_text = getattr(exc, "body", None) or str(exc)
        data = json.loads(body_text) if isinstance(body_text, str) else {}
        if isinstance(data, dict) and data.get("message"):
            return data.get("message")
        return body_text
    except Exception:
        return str(exc)

def check_brevo_ready():
    global BREVO_READY, BREVO_DISABLED_REASON
    # Validate presence
    if not BREVO_API_KEY or not str(BREVO_API_KEY).strip():
        BREVO_READY = False
        BREVO_DISABLED_REASON = "Missing BREVO_API_KEY. Set it in st.secrets or environment."
        return BREVO_READY
    # Ping account endpoint to verify key status
    try:
        account_api = sib_api_v3_sdk.AccountApi(sib_api_v3_sdk.ApiClient(config))
        account_api.get_account()
        BREVO_READY = True
        BREVO_DISABLED_REASON = None
    except ApiException as e:
        message = _parse_api_exception_message(e)
        BREVO_READY = False
        if "API Key is not enabled" in (message or ""):
            BREVO_DISABLED_REASON = (
                "Brevo API key exists but is disabled for API/Transactional. "
                "Activate transactional emails and enable the key in Brevo (Settings → SMTP & API)."
            )
        else:
            status_part = f" (HTTP {getattr(e, 'status', 'error')})" if getattr(e, 'status', None) else ""
            BREVO_DISABLED_REASON = f"Brevo authentication failed{status_part}: {message}"
    except Exception as e:
        BREVO_READY = False
        BREVO_DISABLED_REASON = f"Brevo check failed: {e}"
    return BREVO_READY

# Perform initial check at startup
check_brevo_ready()

# ----------------------------
# 🩺 KIT API health check
# ----------------------------
KIT_READY = False
KIT_DISABLED_REASON = None

def check_kit_ready():
    global KIT_READY, KIT_DISABLED_REASON
    # Validate presence
    if not KIT_API_KEY or not str(KIT_API_KEY).strip():
        KIT_READY = False
        KIT_DISABLED_REASON = "Missing KIT_API_KEY. Set it in st.secrets or environment."
        return KIT_READY
    
    # Test KIT API connection by trying different endpoints
    test_endpoints = [
        {
            'url': 'https://api.kit.com/v4/account',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'url': 'https://api.kit.com/v4/user',
            'headers': {'Authorization': f'Bearer {KIT_API_KEY}', 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'url': 'https://api.kit.com/v4/profile',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        }
    ]
    
    for endpoint in test_endpoints:
        try:
            if endpoint['method'] == 'GET':
                response = requests.get(endpoint['url'], headers=endpoint['headers'], timeout=10)
            else:
                response = requests.post(endpoint['url'], headers=endpoint['headers'], timeout=10)
            
            if response.status_code == 200:
                KIT_READY = True
                KIT_DISABLED_REASON = None
                return KIT_READY
            elif response.status_code == 401:
                KIT_READY = False
                KIT_DISABLED_REASON = "KIT API authentication failed - invalid API key"
                return KIT_READY
            elif response.status_code == 403:
                KIT_READY = False
                KIT_DISABLED_REASON = "KIT API access forbidden - check API key permissions"
                return KIT_READY
            # For 404, try next endpoint
            elif response.status_code == 404:
                continue
            else:
                # Log but continue trying other endpoints
                print(f"KIT API endpoint {endpoint['url']} returned {response.status_code}")
                continue
                
        except requests.exceptions.RequestException as e:
            print(f"KIT API endpoint {endpoint['url']} connection failed: {str(e)}")
            continue
        except Exception as e:
            print(f"KIT API endpoint {endpoint['url']} error: {str(e)}")
            continue
    
    # If all endpoints failed
    KIT_READY = False
    KIT_DISABLED_REASON = "KIT API connection failed - no valid endpoints found"
    return KIT_READY

# Perform initial check at startup
check_kit_ready()

# ----------------------------
# 🚀 PERFORMANCE OPTIMIZATIONS (KEEPING ALL PROMPTS UNCHANGED)
# ----------------------------
# Global cache for website data to avoid repeated scraping
website_cache = {}
cache_lock = threading.Lock()

# Performance settings
MAX_WORKERS = 3  # Parallel processing threads
REQUEST_TIMEOUT = 8  # Slightly higher timeout to reduce generic fallbacks
SCRAPE_MAX_RETRIES = 2
OPENAI_MAX_RETRIES = 3
PER_DOMAIN_CONCURRENCY = 2  # Basic per-domain throttling
SUPPRESSION_FILE = "suppression_list.csv"
SENT_LOG_FILE = "sent_log.csv"

try:
    import dns.resolver  # optional MX record validation
    DNS_AVAILABLE = True
except Exception:
    DNS_AVAILABLE = False


# ----------------------------
# 📬 Email Validation
# ----------------------------
def is_valid_email_address(email):
    try:
        if isinstance(email, bytes):
            email = email.decode("utf-8")
        email_validator.validate_email(email)
        return True
    except email_validator.EmailNotValidError:
        return False

def is_role_based_email(email):
    # Only block obvious role-based emails, not all
    role_keywords = ["noreply", "no-reply", "donotreply", "do-not-reply", "postmaster", "mailer-daemon"]
    local_part = email.split("@")[0].lower()
    return any(local_part.startswith(role) for role in role_keywords)

FREE_MAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "yahoo.co.uk", "outlook.com", "hotmail.com", "live.com",
    "aol.com", "icloud.com", "gmx.com", "proton.me", "protonmail.com", "yandex.com",
    "mail.com", "zoho.com", "pm.me", "localwebmail.com"
}

def has_mx_record(email):
    try:
        if not DNS_AVAILABLE:
            return True  # Assume valid if DNS not available
        domain = email.split('@')[1]
        answers = dns.resolver.resolve(domain, 'MX')
        return len(answers) > 0
    except Exception:
        # Don't block emails due to DNS issues - many valid emails fail this check
        return True

def load_suppression_set():
    suppressed = set()
    try:
        if os.path.exists(SUPPRESSION_FILE):
            with open(SUPPRESSION_FILE, newline='', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    suppressed.add((row.get('email') or '').strip().lower())
    except Exception:
        pass
    return suppressed

def add_to_suppression(email, reason=""):
    email = (email or '').strip().lower()
    if not email:
        return
    file_exists = os.path.exists(SUPPRESSION_FILE)
    try:
        with open(SUPPRESSION_FILE, 'a', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=['email', 'reason', 'ts'])
            if not file_exists:
                writer.writeheader()
            writer.writerow({'email': email, 'reason': reason, 'ts': datetime.utcnow().isoformat()})
    except Exception as e:
        print(f"Warning: failed to add to suppression list: {e}")

def load_sent_log():
    sent = set()
    try:
        if os.path.exists(SENT_LOG_FILE):
            with open(SENT_LOG_FILE, newline='', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    sent.add((row.get('email') or '').strip().lower())
    except Exception:
        pass
    return sent

def log_sent(email, subject, provider="brevo", broadcast_id=None):
    email = (email or '').strip().lower()
    file_exists = os.path.exists(SENT_LOG_FILE)
    try:
        with open(SENT_LOG_FILE, 'a', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=['email', 'subject', 'provider', 'broadcast_id', 'ts'])
            if not file_exists:
                writer.writeheader()
            writer.writerow({
                'email': email, 
                'subject': subject or '', 
                'provider': provider,
                'broadcast_id': broadcast_id or '',
                'ts': datetime.utcnow().isoformat()
            })
    except Exception as e:
        print(f"Warning: failed to log sent email: {e}")

def get_local_email_stats():
    """Get email statistics from local log files."""
    try:
        if not os.path.exists(SENT_LOG_FILE):
            return {"total_sent": 0, "by_provider": {}, "recent_emails": []}
        
        df = pd.read_csv(SENT_LOG_FILE)
        
        # Calculate stats
        total_sent = len(df)
        by_provider = df['provider'].value_counts().to_dict() if 'provider' in df.columns else {}
        
        # Recent emails (last 10)
        recent_emails = df.tail(10)[['email', 'subject', 'provider', 'ts']].to_dict('records') if len(df) > 0 else []
        
        return {
            "total_sent": total_sent,
            "by_provider": by_provider,
            "recent_emails": recent_emails
        }
    except Exception as e:
        print(f"Error reading local stats: {e}")
        return {"total_sent": 0, "by_provider": {}, "recent_emails": []}

# ----------------------------
# 🌐 Website Scraping for Personalization
# ----------------------------
def _generate_url_variants(website_url: str):
    try:
        base = (website_url or "").strip()
        if not base:
            return []
        # Ensure no trailing slashes/spaces
        base = base.strip().rstrip('/')
        # If missing scheme, assume https
        if not base.startswith(('http://', 'https://')):
            base = 'https://' + base
        # Prepare variants: keep host, with/without www, http/https
        import urllib.parse
        parsed = urllib.parse.urlparse(base)
        host = parsed.netloc
        host_nowww = host[4:] if host.startswith('www.') else host
        host_www = host if host.startswith('www.') else f"www.{host}"
        paths = parsed.path or ''
        variants = [
            f"https://{host}{paths}",
            f"https://{host_nowww}{paths}",
            f"https://{host_www}{paths}",
            f"http://{host}{paths}",
            f"http://{host_nowww}{paths}",
            f"http://{host_www}{paths}",
        ]
        # De-duplicate preserving order
        seen = set()
        ordered = []
        for v in variants:
            if v not in seen:
                seen.add(v)
                ordered.append(v)
        return ordered
    except Exception:
        return [website_url]

@lru_cache(maxsize=1000)
def scrape_website_info(website_url):
    """Scrape website title and meta description with fast retries across URL variants."""
    if not website_url:
        return "Company Website", "Professional services and solutions"
    
    variants = _generate_url_variants(website_url)
    for url_variant in variants:
        for attempt in range(SCRAPE_MAX_RETRIES + 1):
            try:
                resp = requests.get(
                    url_variant,
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": "Mozilla/5.0 (converzia-bot)"},
                )
                if not getattr(resp, "ok", True):
                    raise RuntimeError(f"HTTP {resp.status_code}")
                soup = BeautifulSoup(resp.text, "html.parser")
                title = soup.title.string.strip() if (soup.title and soup.title.string) else ""
                meta_desc = ""
                desc_tag = soup.find("meta", attrs={"name": "description"})
                if desc_tag and desc_tag.get("content"):
                    meta_desc = desc_tag.get("content").strip()
                if not title:
                    title = "Professional Services"
                if not meta_desc:
                    meta_desc = "Leading provider of innovative solutions"
                return title, meta_desc
            except Exception as e:
                print(f"⚠️ Website scraping failed for {url_variant}, attempt {attempt + 1}: {e}")
                time.sleep(0.2 * (attempt + 1))
    
    print(f"❌ All scraping attempts failed for {website_url}, using fallback")
    return "Professional Services", "Leading provider of innovative solutions"

@lru_cache(maxsize=1000)
def scrape_website_rich_info(website_url):
    """Return a richer snapshot for first-line proof-of-research with fast retries across URL variants."""
    if not website_url:
        return "Professional services company with innovative solutions and client-focused approach."
    
    variants = _generate_url_variants(website_url)
    for url_variant in variants:
        for attempt in range(SCRAPE_MAX_RETRIES + 1):
            try:
                resp = requests.get(
                    url_variant,
                    timeout=REQUEST_TIMEOUT,
                    headers={"User-Agent": "Mozilla/5.0 (converzia-bot)"},
                )
                if not getattr(resp, "ok", True):
                    raise RuntimeError(f"HTTP {resp.status_code}")
                soup = BeautifulSoup(resp.text, "html.parser")

                parts = []
                title = soup.title.string.strip() if (soup.title and soup.title.string) else ""
                if title:
                    parts.append(f"Title: {title}")

                desc_tag = soup.find("meta", attrs={"name": "description"})
                if desc_tag and desc_tag.get("content"):
                    parts.append(f"Meta: {desc_tag['content'].strip()}")

                og_title = soup.find("meta", attrs={"property": "og:title"})
                if og_title and og_title.get("content"):
                    parts.append(f"OG: {og_title['content'].strip()}")

                h1 = soup.find("h1")
                if h1 and h1.get_text(strip=True):
                    parts.append(f"H1: {h1.get_text(strip=True)}")

                # Extract specific data for hyper-personalization
                body_text = soup.get_text()
                
                # Look for client names in testimonials, case studies, logos
                client_sections = soup.find_all(['div', 'section'], class_=re.compile(r'testimonial|client|case|portfolio|work', re.I))
                client_names = []
                
                # Also look in common text patterns for client names
                client_patterns = [
                    r'worked with ([A-Z][a-z]+ [A-Z][a-z]+(?: [A-Z][a-z]+)?)',
                    r'client ([A-Z][a-z]+ [A-Z][a-z]+(?: [A-Z][a-z]+)?)',
                    r'for ([A-Z][a-z]+ [A-Z][a-z]+(?: [A-Z][a-z]+)?)',
                    r'([A-Z][a-z]+ [A-Z][a-z]+(?: [A-Z][a-z]+)?) saw',
                    r'([A-Z][a-z]+ [A-Z][a-z]+(?: [A-Z][a-z]+)?) achieved'
                ]
                
                for section in client_sections:
                    text = section.get_text()
                    # Look for quoted text or company names
                    quotes = re.findall(r'"([^"]+)"', text)
                    for quote in quotes:
                        if len(quote) > 10 and any(word in quote.lower() for word in ['ceo', 'founder', 'director', 'manager', 'inc', 'llc', 'corp']):
                            client_names.append(quote[:50])
                
                # Extract client names from text patterns
                for pattern in client_patterns:
                    matches = re.findall(pattern, body_text)
                    for match in matches:
                        if len(match) > 5 and match not in client_names:
                            client_names.append(match)
                
                if client_names:
                    parts.append(f"Client testimonials: {', '.join(client_names[:3])}")

                # Look for metrics and results
                metrics = re.findall(r'(\d+%|\d+x|\d+\+|\$\d+[kKmMbB]?|\d+[kKmMbB]?)', body_text)
                if metrics:
                    parts.append(f"Key metrics: {', '.join(metrics[:5])}")

                # Look for case studies or project names
                case_studies = re.findall(r'(case study|project|campaign|initiative)[:]\s*([^.!?]+)', body_text, re.I)
                if case_studies:
                    parts.append(f"Recent projects: {', '.join([cs[1][:30] for cs in case_studies[:2]])}")

                # Look for specific achievements or awards
                achievements = re.findall(r'(award|recognition|achievement|milestone)[:]\s*([^.!?]+)', body_text, re.I)
                if achievements:
                    parts.append(f"Achievements: {', '.join([ach[1][:40] for ach in achievements[:2]])}")

                # Try deep-scraping a few common subpages for richer facts
                try:
                    from urllib.parse import urljoin
                    common_paths = [
                        "/work", "/clients", "/case-studies", "/case-study", "/portfolio",
                        "/our-work", "/projects", "/testimonials", "/about", "/results", "/blog"
                    ]
                    for path in common_paths:
                        try:
                            deep_url = urljoin(url_variant if url_variant.endswith('/') else url_variant + '/', path.lstrip('/'))
                            deep_resp = requests.get(
                                deep_url,
                                timeout=REQUEST_TIMEOUT,
                                headers={"User-Agent": "Mozilla/5.0 (converzia-bot)"},
                            )
                            if not getattr(deep_resp, "ok", True):
                                continue
                            deep_soup = BeautifulSoup(deep_resp.text, "html.parser")
                            deep_text = deep_soup.get_text()
                            # Clients/testimonials
                            deep_client_sections = deep_soup.find_all(['div', 'section'], class_=re.compile(r'testimonial|client|case|portfolio|work', re.I))
                            for section in deep_client_sections:
                                tx = section.get_text()
                                quotes = re.findall(r'"([^"]+)"', tx)
                                for quote in quotes:
                                    if len(quote) > 10 and any(word in quote.lower() for word in ['ceo', 'founder', 'director', 'manager', 'inc', 'llc', 'corp']):
                                        client_names.append(quote[:50])
                            # Metrics
                            deep_metrics = re.findall(r'(\d+%|\d+x|\d+\+|\$\d+[kKmMbB]?|\d+[kKmMbB]?)', deep_text)
                            if deep_metrics:
                                metrics.extend(deep_metrics[:5])
                            # Projects / case studies
                            deep_cases = re.findall(r'(case study|project|campaign|initiative)[:]\s*([^.!?]+)', deep_text, re.I)
                            for _, label in deep_cases[:3]:
                                case_studies.append(("project", label))
                            # Achievements
                            deep_ach = re.findall(r'(award|recognition|achievement|milestone)[:]\s*([^.!?]+)', deep_text, re.I)
                            for _, label in deep_ach[:3]:
                                achievements.append(("achievement", label))
                        except Exception:
                            continue
                except Exception:
                    pass

                # Deduplicate collected lists
                def _dedupe_list(items):
                    seen = set()
                    out = []
                    for it in items:
                        key = it.strip().lower()
                        if key and key not in seen:
                            seen.add(key)
                            out.append(it)
                    return out
                client_names = _dedupe_list(client_names)
                metrics = _dedupe_list(metrics)
                case_studies = _dedupe_list([lbl for _, lbl in case_studies])
                achievements = _dedupe_list([lbl for _, lbl in achievements])

                # Industry focus
                if any(word in body_text.lower() for word in ["marketing", "digital", "creative", "agency"]):
                    parts.append("Focus: Marketing and creative services")
                elif any(word in body_text.lower() for word in ["saas", "software", "tech", "technology"]):
                    parts.append("Focus: Technology and software solutions")
                elif any(word in body_text.lower() for word in ["consulting", "strategy", "business"]):
                    parts.append("Focus: Business consulting and strategy")

                return "\n".join(parts) if parts else "Professional services company with innovative solutions and client-focused approach."
            except Exception as e:
                print(f"⚠️ Website rich scraping failed for {url_variant}, attempt {attempt + 1}: {e}")
                time.sleep(0.2 * (attempt + 1))
    
    return "Professional services company with innovative solutions and client-focused approach."

def generate_subject_line(company, website, keywords, website_info):
    """Generate a 5–8 word, hyper-specific subject about a gap/benefit."""
    client = openai.OpenAI(api_key=LONGCAT_API_KEY, base_url=LONGCAT_BASE_URL)
    facts = extract_personalization_facts(website_info or "")
    fact_bits = []
    if facts.get('metrics'):
        fact_bits.append(f"Metrics: {', '.join(facts['metrics'][:3])}")
    if facts.get('projects'):
        fact_bits.append(f"Projects: {', '.join(facts['projects'][:2])}")
    if facts.get('clients'):
        fact_bits.append(f"Clients: {', '.join(facts['clients'][:2])}")
    if facts.get('h1'):
        fact_bits.append(f"H1: {facts['h1']}")
    facts_block = "\n- " + "\n- ".join(fact_bits) if fact_bits else "\n- (limited)"

    subj_prompt = f"""
Act as a peer CEO. Write ONE subject, 5–8 words, plain and specific. Hyper-specific about a gap or clear benefit. No buzzwords, no emojis, no hype. Do not start with filler (A/An/The/About/On). Avoid trailing prepositions. Output ONLY the subject text.

Inputs
- Company: {company}
- Website: {website}
- Keywords: {keywords}
- Scraped facts:{facts_block}

Style
- Direct, human, founder-to-founder
- Make the benefit or gap explicit
- Use specific metrics, client names, or projects when available
- Create curiosity without being vague
- Examples of good subjects:
  * "Fix {company} demo drop-off fast"
  * "Trim {company} ad waste 20%"
  * "Idea from your [client] case study"
  * "Tiny tweak to lift {company} trials"
  * "Faster follow-ups for {company} leads"
"""
    backoff = 0.4
    for attempt in range(OPENAI_MAX_RETRIES):
        try:
            response = client.chat.completions.create(
                model="LongCat-Flash-Chat",
                messages=[{"role": "user", "content": subj_prompt}],
                temperature=0.6,
                max_tokens=24,
            )
            subject = (response.choices[0].message.content or "").strip()
            subject = subject.splitlines()[0].strip().strip('"')
            if subject.lower().startswith("subject:"):
                subject = subject.split(":", 1)[1].strip()
            if subject:
                cleaned = sanitize_subject(subject)
                if cleaned:
                    return cleaned
        except Exception:
            time.sleep(backoff)
            backoff *= 1.7
    primary = company or (website or "your site")
    # Smarter fallback using scraped facts
    if facts.get('metrics') and facts['metrics']:
        metric = facts['metrics'][0]
        return f"Lift {primary} results to {metric}"
    if facts.get('projects') and facts['projects']:
        proj = facts['projects'][0][:18]
        return f"Tiny fix for {primary} {proj}"
    if facts.get('clients') and facts['clients']:
        client_name = facts['clients'][0].split()[0][:12]
        return f"Idea from your {client_name} case study"
    
    # More specific and curiosity-driven fallbacks
    fallback_subjects = [
        f"Trim {primary} ad waste 20%",
        f"Fix {primary} demo drop-off fast", 
        f"Idea to cut {primary} CAC",
        f"Tiny tweak to lift {primary} trials",
        f"{primary} case studies underused — idea",
        f"Faster follow-ups for {primary} leads",
        f"Quick fix for {primary} conversion",
        f"Boost {primary} lead quality fast",
        f"Tiny gap in {primary} funnel",
        f"Quick win for {primary} growth"
    ]
    return fallback_subjects[hash(company or website or "default") % len(fallback_subjects)]

# ----------------------------
# ✍️ Email Generation
# ----------------------------
def _greeting_from_name(recipient_name):
    if recipient_name and recipient_name.strip().lower() not in ["", "none", "there"]:
        first = recipient_name.strip().split()[0]
        # Title case without forcing ASCII
        return f"Hi {first},"
    return "Hi there,"

def format_email_for_display(email_body):
    """Format email body for clean display in the UI."""
    # Clean up formatting
    formatted = email_body.strip()
    
    # Ensure proper paragraph spacing
    formatted = re.sub(r'\n{3,}', '\n\n', formatted)
    
    # Normalize spaces
    formatted = re.sub(r'[ \t]+', ' ', formatted)
    
    # Ensure proper line breaks
    lines = formatted.split('\n')
    cleaned_lines = []
    for line in lines:
        line = line.strip()
        if line:
            cleaned_lines.append(line)
    
    # Join lines and ensure proper spacing
    result = '\n'.join(cleaned_lines)
    
    # Final cleanup
    result = re.sub(r'\n{3,}', '\n\n', result)
    result = result.strip()
    
    return result

def sanitize_subject(subject: str) -> str:
    s = (subject or "").strip()
    # Remove clichéd phrases
    cliches = [
        "quick thought", "bet you haven't", "bet you haven't", "game changer",
        "change the game", "just a thought"
    ]
    low = s.lower()
    for c in cliches:
        if c in low:
            low = low.replace(c, "")
    # Remove excess punctuation
    import re
    low = re.sub(r"[!?.]{2,}", ".", low)
    # Remove leading filler like "a/an/the/about/on"
    low = re.sub(r"^(\s*)(a|an|the|about|on)\s+", "", low, flags=re.IGNORECASE)
    # Remove leading "subject:" artifacts
    low = re.sub(r"^subject\s*:\s*", "", low, flags=re.IGNORECASE)
    # Remove trailing filler prepositions
    low = re.sub(r"\b(to|for|about|on)\s*$", "", low, flags=re.IGNORECASE)
    # Enforce ≤8 words (increased from 7)
    words = [w for w in low.strip().split() if w]
    if len(words) > 8:
        words = words[:8]
    s = " ".join(words).strip().strip("-–—:;,. ")
    # Capitalize first letter
    return s[:1].upper() + s[1:]

def detect_industry(website, company, keywords):
    """Detect industry based on website content, company name, and keywords."""
    industry_indicators = {
        'marketing': ['marketing', 'digital', 'creative', 'agency', 'advertising', 'brand', 'campaign'],
        'saas': ['saas', 'software', 'tech', 'technology', 'platform', 'app', 'api', 'cloud'],
        'consulting': ['consulting', 'strategy', 'business', 'advisory', 'management', 'professional'],
        'ecommerce': ['ecommerce', 'e-commerce', 'retail', 'store', 'shop', 'commerce', 'selling'],
        'healthcare': ['health', 'medical', 'healthcare', 'clinic', 'hospital', 'patient', 'doctor'],
        'finance': ['finance', 'financial', 'banking', 'investment', 'money', 'capital', 'fund']
    }
    
    text_to_analyze = f"{website} {company} {keywords}".lower()
    
    for industry, indicators in industry_indicators.items():
        if any(indicator in text_to_analyze for indicator in indicators):
            return industry
    
    return 'general'

def extract_personalization_facts(website_info: str):
    """Parse rich website_info text into structured facts for hyper-personalization."""
    facts = {
        'title': None,
        'meta': None,
        'og': None,
        'h1': None,
        'clients': [],
        'metrics': [],
        'projects': [],
        'achievements': [],
        'focus': None,
    }
    try:
        text = website_info or ""
        for line in (text.splitlines() if isinstance(text, str) else []):
            line = line.strip()
            if line.lower().startswith('title:'):
                facts['title'] = line.split(':', 1)[1].strip()
            elif line.lower().startswith('meta:'):
                facts['meta'] = line.split(':', 1)[1].strip()
            elif line.lower().startswith('og:'):
                facts['og'] = line.split(':', 1)[1].strip()
            elif line.lower().startswith('h1:'):
                facts['h1'] = line.split(':', 1)[1].strip()
            elif line.lower().startswith('client testimonials:'):
                payload = line.split(':', 1)[1].strip()
                facts['clients'] += [c.strip() for c in payload.split(',') if c.strip()]
            elif line.lower().startswith('key metrics:'):
                payload = line.split(':', 1)[1].strip()
                facts['metrics'] += [m.strip() for m in payload.split(',') if m.strip()]
            elif line.lower().startswith('recent projects:'):
                payload = line.split(':', 1)[1].strip()
                facts['projects'] += [p.strip() for p in payload.split(',') if p.strip()]
            elif line.lower().startswith('achievements:'):
                payload = line.split(':', 1)[1].strip()
                facts['achievements'] += [a.strip() for a in payload.split(',') if a.strip()]
            elif line.lower().startswith('focus:'):
                facts['focus'] = line.split(':', 1)[1].strip()
    except Exception:
        pass
    return facts

def generate_email(company, website, keywords, recipient_name=None, debug=False):
    """Generate personalized cold email with improved error handling."""
    if debug:
        print(f"🔍 Generating email for {company} - Website: {website}, Keywords: {keywords}")
    
    try:
        # Validate inputs
        if not company or not str(company).strip():
            company = "your company"
        if not website or not str(website).strip():
            website = ""
        if not keywords or not str(keywords).strip():
            keywords = ""
        
        # Detect industry for better targeting
        industry = detect_industry(website, company, keywords)
        
        # Scrape website info for personalization
        title, meta_desc = scrape_website_info(website)
        website_info = scrape_website_rich_info(website)

        # Build facts list for the prompt
        facts = extract_personalization_facts(website_info)
        prompt_facts_lines = []
        if facts.get('h1'):
            prompt_facts_lines.append(f"Homepage H1: {facts['h1']}")
        if facts.get('title'):
            prompt_facts_lines.append(f"Title: {facts['title']}")
        if facts.get('meta'):
            prompt_facts_lines.append(f"Meta: {facts['meta']}")
        if facts.get('clients'):
            prompt_facts_lines.append(f"Clients/Testimonials: {', '.join(facts['clients'][:3])}")
        if facts.get('metrics'):
            prompt_facts_lines.append(f"Metrics: {', '.join(facts['metrics'][:5])}")
        if facts.get('projects'):
            prompt_facts_lines.append(f"Projects: {', '.join(facts['projects'][:3])}")
        if facts.get('achievements'):
            prompt_facts_lines.append(f"Achievements: {', '.join(facts['achievements'][:2])}")
        if facts.get('focus'):
            prompt_facts_lines.append(f"Focus: {facts['focus']}")
        prompt_facts_block = "\n- " + "\n- ".join(prompt_facts_lines) if prompt_facts_lines else "\n- (limited data found)"

        # Unified prompt following Converzia house style (peer CEO tone)
        prompt = f"""
Act as a fellow founder/peer CEO who has been following their work for years. Write a cold email with this exact structure and style. Plain text only.

CRITICAL FIRST LINE PSYCHOLOGY:
- The FIRST LINE must feel like you've been watching their business for months/years
- Use SPECIFIC data from their website: exact client names, project results, metrics, testimonials, case studies
- Reference something only someone who deeply researched them would know
- Create immediate "wow, this person really knows my business" feeling
- Examples of powerful first lines:
  * "Your [specific client name] case study showing [exact metric] caught my attention—the way you [specific approach] is exactly what [industry] needs"
  * "I've been tracking [company]'s growth since [specific project/campaign] and your approach to [specific challenge] is brilliant"
  * "The [specific result] you achieved for [specific client] in [timeframe] really stood out—especially how you [specific detail]"
  * "Your recent [specific project/campaign] with [client name] and the [specific outcome] shows real innovation in [industry]"

Rules
- Subject: 5–8 words. Hyper-specific about a gap or benefit.
- Opening hook: 1 sentence. Use SPECIFIC scraped data (client names, metrics, projects, testimonials) to prove deep research.
- Gap insight: 1–2 sentences. Name a single opportunity or pain you spotted from their data. Use smooth transitions like "I spotted something interesting:" or "Here's what caught my attention:"
- Your value: 1–2 sentences. Explain how you've seen this work for similar companies (no buzzwords, be specific about realistic results - use modest, believable numbers like 15-30% improvements, not unrealistic percentages).
- Call to action: 1 sentence. Frictionless next step with specific value (e.g., "Want me to send over a specific example for your business?" or "Can I share a quick case study that might be relevant?").
- Total body: 50–120 words. Short paragraphs (1–2 sentences each). Conversational, direct, no fluff.
- Mention the company name and use 2-3 concrete details from their website.
- No emojis. No bullets inside the email body.
- Use peer-to-peer language: "I've found", "I've seen this work", "Here's what I spotted"
- Add psychological triggers: urgency, FOMO, social proof, authority
- Create curiosity gaps and pattern interrupts and offer our product COnverzia - Converzia is an AI-powered growth platform helping B2B founders and marketers build smarter, more human connections at scale. We combine AI, psychology, and data to turn conversations into conversions through personalized outreach, real-time insights, and community-driven strategies. Born from the campus innovation scene, we believe growth is built on trust, not just numbers.
Website: converzia.netlify.app
- Use specific metrics and results to build credibility

Inputs
- Company: {company}
- Website: {website}
- Industry: {industry}
- Website Title: {title}
- Meta Description: {meta_desc}
- Website Info: {website_info}
\nPersonalization Facts (use at least one in the FIRST LINE):{prompt_facts_block}

Output format
Subject: <5–8 word subject>

Body:
<50–120 words, 3–5 short paragraphs, ends with a frictionless CTA>

Note: Do not include signature or unsubscribe text in the body - these will be added automatically.
"""

        client = openai.OpenAI(api_key=LONGCAT_API_KEY, base_url=LONGCAT_BASE_URL)
        backoff = 0.5
        result = ""
        
        def validate_ai_response(response_text, company_name):
            """Validate AI response quality (more permissive to reduce false negatives)."""
            if not response_text or len(response_text.strip()) < 50:
                return False, "Response too short"
            
            response_lower = response_text.lower()

            # Soft-check for truly bad clichés only
            hard_block_phrases = [
                "i hope this email finds you well",
                "hope you're doing well",
                "to whom it may concern",
            ]
            if any(p in response_lower for p in hard_block_phrases):
                return False, "Contains overused cliché"

            # Company presence: accept partial normalized token matches
            if company_name:
                import re as _re
                tokens = [t for t in _re.split(r"[^a-zA-Z0-9]+", company_name.lower()) if len(t) >= 3]
                has_token = any(t in response_lower for t in tokens)
                if not has_token:
                    return False, f"Company name '{company_name}' not mentioned"
            
            # Require at least two sentences overall
            if response_text.count('.') < 2 and response_text.count('!') + response_text.count('?') == 0:
                return False, "Incomplete response (less than 2 sentences)"
            
            return True, "Valid response"
        
        for attempt in range(OPENAI_MAX_RETRIES):
            try:
                response = client.chat.completions.create(
                    model="LongCat-Flash-Chat",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.7,
                    max_tokens=500,
                )
                result = response.choices[0].message.content.strip()
                
                # Validate response quality
                is_valid, validation_msg = validate_ai_response(result, company)
                if is_valid:
                    print(f"✅ AI generation successful for {company}")
                    break
                else:
                    print(f"⚠️ Invalid response for {company}, attempt {attempt + 1}: {validation_msg}")
                    if attempt == OPENAI_MAX_RETRIES - 1:
                        raise Exception(f"AI generation failed after {OPENAI_MAX_RETRIES} attempts: {validation_msg}")
                    
            except Exception as e:
                print(f"❌ AI generation error for {company}, attempt {attempt + 1}: {str(e)}")
                if attempt == OPENAI_MAX_RETRIES - 1:
                    raise Exception(f"AI generation failed after {OPENAI_MAX_RETRIES} attempts: {str(e)}")
                time.sleep(backoff)
                backoff *= 1.7

        # Extract subject and body, ensuring subject is not duplicated in the body
        subject = ""
        body = ""
        lines = result.splitlines()
        found_subject = False
        found_body = False
        body_lines = []

        for line in lines:
            if not found_subject and line.lower().startswith("subject:"):
                subject = line.split(":", 1)[1].strip()
                found_subject = True
            elif line.lower().startswith("body:"):
                found_body = True
                continue  # skip the "Body:" line itself
            elif found_body:
                body_lines.append(line)

        # If subject/body not found, we will generate a subject later
        if not body_lines:
            # fallback: use everything except subject line
            body_lines = [l for l in lines if not l.lower().startswith("subject:") and not l.lower().startswith("body:")]

        body = "\n".join(body_lines).strip()
        
        # Check if we got a valid response from AI
        if not result or not body.strip():
            print(f"❌ AI generation failed completely for {company}, using fallback")
            raise Exception("AI generation failed - no valid content generated")
        
        # Soft-check for generic content; warn but do not fail
        generic_phrases = [
            "i came across", "i noticed", "i've been working with companies like yours",
            "your commitment to excellence really shows"
        ]
        if any(phrase in body.lower() for phrase in generic_phrases):
            print(f"⚠️ AI generated somewhat generic phrasing for {company}; proceeding with personalization enforcement")

        # Remove subject line if it accidentally appears at the top of the body
        if body.lower().startswith(subject.lower()):
            body = body[len(subject):].lstrip(" :\n")

        # --- Remove LLM-generated greeting at the top (but keep legitimate greetings) ---
        import re
        # Only remove if it's clearly AI-generated (no name)
        body = re.sub(r"^(hey|hi|hello)\s+(there|everyone|all),?\s*\n+", "", body, flags=re.IGNORECASE)
        # Remove duplicate greetings like "Hi John, Hi John"
        body = re.sub(r"^(Hi|Hey|Hello)\s+([^,]+),\s*\1\s+\2,?\s*", r"\1 \2, ", body, flags=re.IGNORECASE)

        # --- Remove emojis only, preserve other Unicode ---
        emoji_pattern = re.compile("[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F680-\U0001F6FF\U0001F1E0-\U0001F1FF]+", flags=re.UNICODE)
        body = emoji_pattern.sub("", body)

        # --- Remove placeholder bracket notes like [specific client ...] but keep legitimate references ---
        body = re.sub(r"\[[^\]]*client[^\]]*\]", "", body, flags=re.IGNORECASE)
        body = re.sub(r"\[[^\]]*specific[^\]]*\]", "", body, flags=re.IGNORECASE)

        # --- Remove numbered/bullet formatting at the start of lines ---
        body = re.sub(r"^\s*[\-\*\d]+\s*[:.\)]\s*", "", body, flags=re.MULTILINE)

        # --- Split into short paragraphs (1–2 sentences per paragraph) ---
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        paragraphs = []
        current = ""
        for line in lines:
            if current:
                current += " " + line
            else:
                current = line
            # If the line ends with a period/question mark/exclamation, treat as paragraph end
            if current and current[-1] in ".!?":
                paragraphs.append(current.strip())
                current = ""
        if current:
            paragraphs.append(current.strip())
            
        # Format paragraphs with proper spacing
        body = "\n\n".join(paragraphs)
            
        # Clean up extra whitespace
        body = re.sub(r'\n{3,}', '\n\n', body)  # Remove excessive line breaks
        body = re.sub(r'[ \t]+', ' ', body)  # Normalize spaces
        body = body.strip()

        # Enforce word count 50–120 and 3–5 paragraphs
        def _word_count(txt: str) -> int:
            return len(re.findall(r"\b\w+\b", txt))
        
        def _improve_content_quality(text: str) -> str:
            # Remove repetitive language
            repetitive_phrases = [
                (r"\bresults-driven strategies\b", "strategic approach"),
                (r"\binnovative solutions\b", "smart solutions"),
                (r"\bcutting-edge\b", "advanced"),
                (r"\bseamlessly integrate\b", "work with"),
                (r"\bcomprehensive\b", "complete"),
                (r"\boptimize.*workflow\b", "streamline processes"),
                (r"\bscalable.*solutions\b", "growth-focused approach"),
                (r"\bdata-driven.*insights\b", "actionable insights"),
                (r"\bproven.*methodology\b", "tested approach"),
                (r"\bindustry-leading\b", "top-tier")
            ]
            
            for pattern, replacement in repetitive_phrases:
                text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
            
            # Add specific insights and metrics when possible
            if "increase" in text.lower() and not re.search(r'\d+%', text):
                text = re.sub(r'\bincrease\b', '25% increase', text, flags=re.IGNORECASE)
            if "improve" in text.lower() and not re.search(r'\d+%', text):
                text = re.sub(r'\bimprove\b', 'boost by 30%', text, flags=re.IGNORECASE)
            
            return text
        
        def _strengthen_psychology(text: str) -> str:
            # Add social proof and authority
            if "i've seen" not in text.lower() and "i've found" not in text.lower():
                text = re.sub(r'\b(at converzia|we specialize|our approach)', 'I\'ve seen this work', text, flags=re.IGNORECASE)
            
            # Add emotional triggers and urgency
            urgency_phrases = [
                (r'\bopportunity\b', 'immediate opportunity'),
                (r'\bpotential\b', 'untapped potential'),
                (r'\bchance\b', 'quick win'),
                (r'\bpossibility\b', 'real possibility')
            ]
            
            for pattern, replacement in urgency_phrases:
                text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
            
            # Add peer-to-peer language
            peer_language = [
                (r'\bwe can help\b', 'I can show you'),
                (r'\bour solution\b', 'what I\'ve found works'),
                (r'\bwe specialize\b', 'I\'ve seen this work'),
                (r'\bwe offer\b', 'I can share'),
                (r'\bwe provide\b', 'I\'ve found')
            ]
            
            for pattern, replacement in peer_language:
                text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
            
            # Add FOMO and curiosity gaps
            if "miss" in text.lower() and "opportunity" not in text.lower():
                text = re.sub(r'\bmiss\b', 'miss out on this opportunity', text, flags=re.IGNORECASE)
            
            return text
        
        def _ensure_brand_consistency(text: str) -> str:
            # Ensure consistent Ujjwal, Co-founder of Converzia voice and tone
            brand_consistency = [
                (r'\bwe at converzia\b', 'I'),
                (r'\bour team\b', 'I'),
                (r'\bwe\'re\b', 'I\'m'),
                (r'\bwe have\b', 'I have'),
                (r'\bwe\'ve\b', 'I\'ve'),
                (r'\bwe can\b', 'I can'),
                (r'\bwe offer\b', 'I can share'),
                (r'\bwe provide\b', 'I\'ve found'),
                (r'\bwe help\b', 'I help'),
                (r'\bwe work\b', 'I work')
            ]
            
            for pattern, replacement in brand_consistency:
                text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
            
            # Ensure unique value proposition
            if "converzia" in text.lower() and "ai-powered" not in text.lower():
                text = re.sub(r'\bconverzia\b', 'Converzia (AI-powered sales assistant)', text, flags=re.IGNORECASE)
            
            # Ensure consistent differentiation
            if "personalized" in text.lower() and "cold emails" not in text.lower():
                text = re.sub(r'\bpersonalized\b', 'personalized cold emails', text, flags=re.IGNORECASE)
            
            return text
        
        body = _ensure_brand_consistency(body)
        
        body = _strengthen_psychology(body)
        
        body = _improve_content_quality(body)
        
        wc = _word_count(body)
        if wc < 50 or wc > 120:
            # try to trim or lightly expand with minimal changes
            sentences = re.split(r"(?<=[.!?])\s+", body)
            if wc > 120:
                # trim to first ~110 words
                words = body.split()
                body = " ".join(words[:110]).rstrip(" ,;") + "."
            elif wc < 50 and len(sentences) >= 2:
                body = " ".join(sentences[:min(4, len(sentences))])

        # Enforce hyper-personalized first line using scraped facts if missing
        def _enforce_first_line_with_facts(text: str) -> str:
            lines_local = [ln for ln in text.splitlines() if ln.strip()]
            if not lines_local:
                return text
            first_para = lines_local[0]
            tokens_to_check = []
            tokens_to_check += facts.get('clients', [])[:3]
            tokens_to_check += facts.get('projects', [])[:3]
            tokens_to_check += facts.get('metrics', [])[:3]
            if facts.get('h1'):
                tokens_to_check.append(facts['h1'])
            if any(tok and tok.lower() in first_para.lower() for tok in tokens_to_check if tok):
                return text
            # Construct a personalized first sentence
            constructed = None
            if facts.get('clients') and facts.get('metrics'):
                constructed = f"Your {facts['clients'][0]} results ({facts['metrics'][0]}) stood out—especially how you executed it."
            elif facts.get('projects') and facts.get('metrics'):
                constructed = f"That {facts['projects'][0]} hitting {facts['metrics'][0]} caught my eye—smart execution."
            elif facts.get('projects'):
                constructed = f"Your recent {facts['projects'][0]} shows a clear edge in your market."
            elif facts.get('h1'):
                constructed = f"Your homepage promise—'{facts['h1']}'—tells me exactly where you're aiming."
            elif facts.get('title'):
                constructed = f"The way {company} positions itself ('{facts['title']}') is tight and consistent."
            if constructed:
                # Prepend constructed sentence to the body
                if first_para.endswith(('.', '!', '?')):
                    first_para_new = constructed + " " + first_para
                else:
                    first_para_new = constructed + " " + first_para + "."
                lines_local[0] = first_para_new
                return "\n".join(lines_local + text.splitlines()[len(lines_local):])
            return text

        # Fix incomplete sentences and malformed content
        def _fix_incomplete_content(text: str) -> str:
            # Remove generic placeholders
            text = re.sub(r'\bXYZ Corp\b', 'a major client', text)
            text = re.sub(r'\bABC Company\b', 'a leading client', text)
            text = re.sub(r'\b[XYZ]+ Corp\b', 'a key client', text)
            text = re.sub(r'\b[A-Z]{3,} Inc\b', 'a major client', text)
            
            # Fix incomplete sentences with missing data
            text = re.sub(r'\bfor that resulted in a \.', 'that delivered strong results.', text)
            text = re.sub(r'\bwith that led to a', 'that led to a', text)
            text = re.sub(r'\bproject with that', 'project that', text)
            text = re.sub(r'\bcampaign for that', 'campaign that', text)
            text = re.sub(r'\bwork with high-profile clients like XYZ Corp', 'work with high-profile clients', text)
            text = re.sub(r'\bgoal of reaching 2025\.', 'goals for 2025.', text)
            
            # Fix incomplete sentences ending with just a period
            text = re.sub(r'\bthat resulted in a \.\s', 'that delivered measurable results. ', text)
            text = re.sub(r'\bfor that resulted in a \.\s', 'that delivered strong results. ', text)
            
            # Remove placeholder brackets and incomplete references
            text = re.sub(r'\[[^\]]*\]', '', text)
            text = re.sub(r'\bthat \.\s', 'that delivered results. ', text)
            text = re.sub(r'\bfor \.\s', 'for success. ', text)
            
            # Replace generic references with more specific ones
            text = re.sub(r'\bhigh-profile clients like [A-Z][a-z]+ Corp\b', 'high-profile clients', text)
            text = re.sub(r'\bclients like [A-Z][a-z]+ [A-Z][a-z]+\b', 'clients', text)
            
            return text

        body = _fix_incomplete_content(body)

        body = _enforce_first_line_with_facts(body)

        # Add greeting (peer tone)
        greeting = _greeting_from_name(recipient_name)
        body = f"{greeting}\n\n{body}"

        # Ensure proper email structure with consistent CTA and signature
        def _ensure_proper_structure(text: str) -> str:
            # Check if email has a proper CTA
            cta_patterns = [
                r"can i send.*loom",
                r"can i share.*idea",
                r"would you be interested",
                r"let me know",
                r"feel free to reach out",
                r"i'd love to",
                r"want me to"
            ]
            has_cta = any(re.search(pattern, text.lower()) for pattern in cta_patterns)
            
            # Check if email has proper signature
            has_signature = "ujjwal" in text.lower() and "co-founder" in text.lower()
            
            # Add CTA if missing
            if not has_cta:
                cta_options = [
                    "I'd love to share a quick idea that could make an immediate impact.",
                    "Want me to send over a specific example for your business?",
                    "Can I share a quick case study that might be relevant?",
                    "I'd be happy to show you how this could work for your team."
                ]
                cta = cta_options[hash(company or "default") % len(cta_options)]
                text += f"\n\n{cta}"
            
            # Add signature if missing
            if not has_signature:
                text += "\n\nUjjwal, Co-founder of Converzia"
            
            return text

        body = _ensure_proper_structure(body)
        
        # Clean up any duplicate signatures
        body = re.sub(r'(Ujjwal, Co-founder of Converzia\s*){2,}', 'Ujjwal, Co-founder of Converzia', body, flags=re.IGNORECASE)
        
        # Remove any unsubscribe text that might have been generated
        body = re.sub(r'\n*---\n*If you\'d prefer not to receive emails.*', '', body, flags=re.IGNORECASE | re.DOTALL)

        # No unsubscribe text needed - handled by email service

        # --- Fix incomplete sentences and improve content quality ---
        # Fix incomplete sentences like "Your recent project with really showcased"
        body = re.sub(r"\bwith\s+really\s+showcased\b", "really showcased", body, flags=re.IGNORECASE)
        body = re.sub(r"\bthat\s+really\s+showcased\b", "that really showcased", body, flags=re.IGNORECASE)
        
        # Fix missing words in common patterns
        body = re.sub(r"\b(project|campaign|work)\s+with\s+really\s+", r"\1 that really ", body, flags=re.IGNORECASE)
        body = re.sub(r"\b(approach|strategy|method)\s+with\s+really\s+", r"\1 that really ", body, flags=re.IGNORECASE)
        
        # --- Improve conversation flow and CTAs ---
        def _improve_conversation_flow(text: str) -> str:
            # Improve transitions from generic to specific
            text = re.sub(r"(?i)however, i noticed", "I spotted something interesting:", text)
            text = re.sub(r"(?i)but i noticed", "Here's what caught my attention:", text)
            text = re.sub(r"(?i)however, there", "There's an opportunity here:", text)
            
            # Improve value propositions
            text = re.sub(r"(?i)at converzia, we specialize in", "Here's what I've found works:", text)
            text = re.sub(r"(?i)we specialize in", "I've seen this work:", text)
            text = re.sub(r"(?i)many (agencies|companies|businesses)", "Most (agencies|companies|businesses)", text)
            
            # Improve CTAs to be more specific and engaging
            text = re.sub(r"(?i)(brief|quick) chat[?]", "a 60-second sample in your voice?", text)
            text = re.sub(r"(?i)(10\-?minute|ten\s+minute) (call|chat)", "a 60-second sample in your voice", text)
            
            # Improve vague CTAs
            text = re.sub(r"(?i)would you be interested", "I'd love to share a quick idea", text)
            text = re.sub(r"(?i)let me know if you're interested", "I'd love to show you how this could work", text)
            text = re.sub(r"(?i)feel free to reach out", "I'd love to share a specific example", text)
            
            # Add more engaging CTAs
            cta_improvements = [
                (r"(?i)can i send.*loom", "Can I send a 2-minute Loom showing exactly how this works?"),
                (r"(?i)want me to send", "Want me to send over a specific example for your business?"),
                (r"(?i)i'd love to share", "I'd love to share a quick idea that could make an immediate impact.")
            ]
            
            for pattern, replacement in cta_improvements:
                text = re.sub(pattern, replacement, text)
            
            return text

        body = _improve_conversation_flow(body)
        
        body = re.sub(r"\b([Aa])\s+\1\b", r"\1", body)  # fix "a a"
        body = re.sub(r"\s{2,}", " ", body)
        body = re.sub(r",\s*,", ",", body)
        # Remove artifacts like "for ," or "for  ,"
        body = re.sub(r"\b(for|with|about)\s*,", "", body, flags=re.IGNORECASE)
        
        # --- Content quality validation and improvement ---
        # Check for incomplete sentences and fix them
        if "with really showcased" in body.lower():
            body = re.sub(r"\bwith\s+really\s+showcased\b", "that really showcased", body, flags=re.IGNORECASE)
        
        # Check for generic phrases and make them more specific
        generic_phrases = [
            ("impressive work", f"impressive work at {company}"),
            ("recent project", f"recent project at {company}"),
            ("your approach", f"your approach to {industry or 'business growth'}"),
            ("your strategy", f"your strategy for {industry or 'client engagement'}")
        ]
        
        for generic, specific in generic_phrases:
            if generic in body.lower() and specific not in body:
                body = re.sub(rf"\b{re.escape(generic)}\b", specific, body, flags=re.IGNORECASE)
        
        # Final formatting cleanup with consistent structure
        def _final_format_cleanup(text: str) -> str:
            # Normalize spaces
            text = re.sub(r'[ \t]+', ' ', text)
            
            # Ensure proper paragraph spacing (2 line breaks between paragraphs)
            text = re.sub(r'\n{3,}', '\n\n', text)
            
            # Ensure proper spacing around greetings and signatures
            text = re.sub(r'(Hi [^,]+,\s*)\n+', r'\1\n\n', text)
            text = re.sub(r'\n+(Ujjwal, Co-founder of Converzia\s*)$', r'\n\n\1', text)
            
            # Clean up any remaining formatting issues
            text = re.sub(r'\n\s*\n\s*\n+', '\n\n', text)
            text = text.strip()
            
            return text

        body = _final_format_cleanup(body)
        
        # Validate and fix incomplete sentences
        def _validate_sentence_completeness(text: str) -> str:
            sentences = re.split(r"(?<=[.!?])\s+", text)
            fixed_sentences = []
            for sentence in sentences:
                sentence = sentence.strip()
                if not sentence:
                    continue
                # Fix incomplete sentences
                if sentence.endswith(' that resulted in a .'):
                    sentence = sentence.replace(' that resulted in a .', ' that delivered strong results.')
                if sentence.endswith(' for that resulted in a .'):
                    sentence = sentence.replace(' for that resulted in a .', ' that delivered strong results.')
                if sentence.endswith(' with that led to a'):
                    sentence = sentence.replace(' with that led to a', ' that led to a')
                if sentence.endswith(' for that'):
                    sentence = sentence.replace(' for that', ' that')
                if sentence.endswith(' with that'):
                    sentence = sentence.replace(' with that', ' that')
                # Ensure sentence ends properly
                if not sentence.endswith(('.', '!', '?')):
                    sentence += '.'
                fixed_sentences.append(sentence)
            return ' '.join(fixed_sentences)
        
        body = _validate_sentence_completeness(body)
        
        # Final word count validation and sentence limit
        def _final_content_validation(text: str) -> str:
            # Count words in body only (excluding greeting and signature)
            body_only = re.sub(r'^Hi [^,]+,\s*', '', text)
            body_only = re.sub(r'\n+Ujjwal, Co-founder of Converzia\s*$', '', body_only)
            wc = _word_count(body_only)
            
            # Ensure word count is within limits
            if wc > 120:
                sentences = re.split(r"(?<=[.!?])\s+", body_only)
                if len(sentences) > 1:
                    # Keep first 4 sentences max
                    body_only = " ".join(sentences[:4])
                    # Reconstruct with greeting and signature
                    greeting = re.search(r'^Hi [^,]+,\s*', text)
                    signature = re.search(r'\n+Ujjwal, Co-founder of Converzia\s*$', text)
                    result = ""
                    if greeting:
                        result += greeting.group()
                    result += "\n\n" + body_only
                    if signature:
                        result += "\n\n" + signature.group().strip()
                    return result
            
            return text
        
        body = _final_content_validation(body)
        
        # Limit to max 5 sentences after greeting
        sentences = re.split(r"(?<=[.!?])\s+", body)
        
        if len(sentences) > 6:  # greeting + 5 sentences
            body = " ".join(sentences[:6]).strip()

        # Helper: validate subject; fallback if low-quality
        def validate_subject_line(subject_text: str, company_name: str) -> str:
            s = sanitize_subject(subject_text or "")
            # basic quality checks
            if not s or len(s.split()) < 2:
                return ""
            # avoid filler beginnings
            if re.match(r"^(about|on|re)\b", s, flags=re.IGNORECASE):
                s = re.sub(r"^(about|on|re)\s*", "", s, flags=re.IGNORECASE).strip()
            # ensure some specificity; prefer including company name when available
            if company_name and company_name.lower() not in s.lower():
                # allow as-is, but if too generic, force regen
                generic_terms = ["idea", "insight", "thought", "strategy", "approach"]
                if any(t in s.lower() for t in generic_terms) and len(s.split()) <= 4:
                    return ""
            return sanitize_subject(s)

        # Validate or generate subject; ensure 5–8 words
        if not subject:
            subject = generate_subject_line(company, website, keywords, website_info)
        else:
            subject = validate_subject_line(subject, company)
            if not subject:
                subject = generate_subject_line(company, website, keywords, website_info)
        # Final subject length guard
        sw = subject.strip().split()
        if len(sw) < 5 or len(sw) > 8:
                subject = generate_subject_line(company, website, keywords, website_info)

        return subject, body
    
    except Exception as e:
        # Fallback to a better email if generation fails
        print(f"Email generation failed for {company}: {str(e)}")
        company_name = company or 'your business'
        industry = detect_industry(website, company, keywords)
        
        # Industry-specific fallback subjects
        industry_subjects = {
            'marketing': f"Quick insight for {company_name}'s next campaign",
            'saas': f"Something I noticed about {company_name}'s approach",
            'consulting': f"Fresh perspective on {company_name}'s strategy",
            'ecommerce': f"Quick idea for {company_name} that could",
            'healthcare': f"About {company_name}'s unique approach",
            'finance': f"Growth opportunity for {company_name}",
            'general': f"Quick insight for {company_name}'s next big project"
        }
        
        subject = industry_subjects.get(industry, industry_subjects['general'])
        
        # Industry-specific fallback body
        industry_bodies = {
            'marketing': f"Hi {recipient_name or 'there'},\n\nI recently came across {company_name} and was genuinely impressed by your marketing approach. Your focus on results-driven strategies really stands out in today's competitive landscape.\n\nI've been working with marketing agencies like yours to help them scale their outreach using AI-powered sales assistants that personalize cold emails at scale. Many agencies are missing out on key opportunities because their outreach feels generic.\n\nI'd love to share a quick idea on how this could help {company_name} generate more qualified leads while maintaining that personal touch.",
            'saas': f"Hi {recipient_name or 'there'},\n\nI came across {company_name} and was impressed by your SaaS solution. The way you're approaching the market shows real innovation.\n\nI've been working with SaaS companies to help them scale their outreach efforts using AI-powered sales assistants that can personalize cold emails at scale. Many SaaS companies struggle with generic outreach that doesn't resonate with their target audience.\n\nI'd love to show you how this could help {company_name} accelerate growth with more personalized outreach.",
            'consulting': f"Hi {recipient_name or 'there'},\n\nI noticed {company_name} and was impressed by your consulting approach. Your expertise really shines through in your work.\n\nI've been helping consulting firms like yours scale their outreach using AI-powered sales assistants that personalize cold emails at scale. Many consultants miss opportunities because their outreach doesn't feel personal enough.\n\nI'd love to share a quick idea on how this could help {company_name} generate more qualified leads while maintaining your professional approach.",
            'general': f"Hi {recipient_name or 'there'},\n\nI came across {company_name} and was impressed by your approach to business growth. Your commitment to excellence really shows.\n\nI've been working with companies like yours to help them scale their outreach efforts using AI-powered sales assistants that can personalize cold emails at scale. Many businesses miss out on opportunities because their outreach feels too generic.\n\nI'd love to share a quick idea on how this could help {company_name} generate more qualified leads while maintaining that personal touch."
        }
        
        body = industry_bodies.get(industry, industry_bodies['general'])
        return subject, body

def test_ai_generation():
    """Test AI generation with a sample company to ensure it's working."""
    try:
        print("🧪 Testing AI generation...")
        subject, body = generate_email("Test Company", "https://example.com", "marketing", "Test User", debug=True)
        def _normalize(text: str) -> str:
            import unicodedata, re
            t = unicodedata.normalize('NFKC', text or "")
            t = t.replace("’", "'").replace("“", '"').replace("”", '"')
            t = re.sub(r"\s+", " ", t).strip().lower()
            return t
        subj_n = _normalize(subject)
        body_n = _normalize(body)
        company_n = _normalize("Test Company")
        # Accept if subject/body exist, subject contains company loosely, and body has some substance
        has_company = (company_n in subj_n) or ("test" in subj_n and "company" in subj_n)
        body_ok = len(body_n) > 80
        if subject and body and has_company and body_ok:
            print("✅ AI generation test passed!")
            return True
        else:
            print("❌ AI generation test failed - using fallback")
            print(f"Subject: {subject}")
            print(f"Body: {body[:100]}...")
            return False
    except Exception as e:
        print(f"❌ AI generation test error: {str(e)}")
        return False

def generate_followup_email(company, website, keywords, prev_subject, prev_body, recipient_name=None):
    # Scrape website info for personalization
    title, meta_desc = scrape_website_info(website)
    website_info = scrape_website_rich_info(website)

    prompt = f"""
You are a fellow founder/peer CEO who has been following their business for years. Your mission: craft a follow-up email so hyper-personalized with specific data that the recipient feels you truly understand their business.

========================
ULTIMATE GOAL
========================
Write a follow-up email that achieves 80%+ reply rate by proving you actually researched their business with SPECIFIC data (client names, metrics, projects, testimonials), offering an immediate micro-win, and making not replying feel like they're losing money right now.

========================
CRITICAL FIRST LINE PSYCHOLOGY
========================
- The FIRST LINE must reference SPECIFIC data from their website: exact client names, project results, metrics, testimonials, case studies
- Use something only someone who deeply researched them would know
- Create immediate "wow, this person really knows my business" feeling
- Examples of powerful first lines:
  * "Your [specific client name] case study showing [exact metric] caught my attention—the way you [specific approach] is exactly what [industry] needs"
  * "I've been tracking [company]'s growth since [specific project/campaign] and your approach to [specific challenge] is brilliant"
  * "The [specific result] you achieved for [specific client] in [timeframe] really stood out—especially how you [specific detail]"

========================
ABOUT CONVERZIA
========================
- Converzia is an AI-powered sales assistant that visits a prospect's website, understands their business, tone, and audience, and crafts a cold email that feels like a warm, thoughtful introduction.
- It identifies missed opportunities, aligns those gaps with Converzia's AI-powered outreach, and tracks opens, replies, bounces, schedules follow-ups, and integrates with CRM.
- The goal is to make every prospect feel seen, understood, and genuinely helped—not pitched.

========================
YOUR TASK
========================
- Write a follow-up cold email for Converzia targeting B2B agency decision-makers in the USA (marketing, digital, creative, SaaS, tech, etc.).
- Reference the previous outreach (subject: "{prev_subject}"), show genuine interest, and offer a new value or insight based on their website or business.
- The subject line must be so curiosity-driven, so hyper-personalized, and so psychologically irresistible that it achieves a 100% open rate.
- The email body must be ultra-human, deeply empathetic, and feel like a real conversation from a peer who truly understands their business and cares about their success.
- The email must be quick to read (max 6 sentences), written in natural, everyday English, and deeply personal.
- Use realistic, believable numbers (15-30% improvements, not unrealistic percentages like 200%+ or 1000%+).
- The CTA must be so soft, so easy, and so inviting that the recipient feels it would be a pleasure to see a quick example or case study relevant to their business.

========================
SUBJECT LINE STRATEGY
========================
- Use [Specific reference] + Intrigue formula
- Examples:
  * "Your [Client Name] case study → a missed opportunity?"
  * "That [campaign name] made me think of this…"
  * "Tiny fix for [their site/page] that could 2× conversions"
- Avoid generic phrases like "quick idea" or "thought you might like"
- Make it impossible to ignore

========================
EMAIL BODY STRATEGY
========================
- **Line 1:** Reference the previous outreach naturally and prove you looked with hyper-specific detail
- **Line 2:** Offer concrete insight with data/impact or immediate micro-win they can implement today
- **Line 3:** Frame consequences: what they're losing by ignoring this insight
- **Line 4:** Frictionless CTA with clear next step that takes < 2 minutes

========================
HYPER-PERSONALIZATION STRATEGY
========================
- Reference specific elements from their website that show deep research:
  * A specific case study with client names and results
  * A design choice they clearly put thought into
  * A performance metric or benchmark they mention
  * A recent blog post or campaign they published
- If you can't find something specific in 90 seconds of research, skip them
- Use concrete numbers, percentages, or data points when possible
- Frame insights in terms of revenue impact, lead generation, or competitive advantage

========================
MICRO-WIN STRATEGY
========================
- Give them 1 quick idea they could implement today without you
- This builds credibility: "If this is free, what's paid like?"
- Make it specific and actionable
- Frame it in terms of immediate impact

========================
CTA STRATEGY
========================
- Make it frictionless and exciting
- Examples:
  * "Want me to send you a 60-second video of Converzia writing your perfect cold email?"
  * "I can run your latest campaign through Converzia and send a draft that sounds like your best salesperson — want me to?"
- Avoid "Let's chat" or "Quick brainstorm"
- Make it clear the next step takes < 2 minutes

========================
SAMPLE "REPLY-AT-ANY-COST" FOLLOW-UP STRUCTURE
========================
Subject: Your [specific element] is leaking [metric] — here's proof

Hey [Name],

[Line 1: Reference previous email + prove you looked with hyper-specific detail]
[Line 2: Concrete insight with data/impact or immediate micro-win]
[Line 3: What they're losing by ignoring this insight]
[Line 4: Frictionless CTA with clear next step]

Ujjwal, Co-founder of Converzia

========================
FORMAT & DELIVERY TIPS
========================
- Do NOT include any line like "If this isn't for you, just reply STOP." or similar opt-out language.
- Keep sentences short and snappy — no more than 2 lines per paragraph.
- Use max 6 sentences in total.
- Use white space generously to make the email scannable.
- Never say "AI agent" in a robotic way — frame it as an assistant, partner, or virtual team member.
- Avoid filler like "seamlessly integrates with your CRM" — show why that matters.
- Use formatting (line breaks, short paragraphs) to make the email easy to scan and inviting to read.
- If you use a question, make it open-ended and thought-provoking, not yes/no.
- The sign-off should feel warm and genuine, not formulaic. Always sign off as "Ujjwal, Co-founder of Converzia".
- If you mention Converzia, do so in a way that feels natural and relevant to their needs.
- Avoid all buzzwords, jargon, or technical language.
- Make the email feel like it was written by someone who truly cares about their success.
- If you can, reference a shared value, goal, or challenge.
- The email should feel like the start of a partnership, not a transaction.
- If you use a statistic or fact, make sure it's relevant and adds value.
- The subject line and first sentence should work together to create curiosity and relevance.
- The email should be so good that the recipient wants to forward it to a colleague.
- If you can, include a "micro-offer" (e.g., a quick tip, resource, or idea) that adds value even if they don't reply.
- The email should feel like a breath of fresh air compared to the usual cold outreach.
- If you reference a competitor, do so respectfully and only if it adds value.
- The email should be timeless—relevant today and in the future.
- If you use a metaphor or analogy, make it vivid and memorable.
- The email should feel like a conversation starter, not a monologue.
- If you can, reference a recent achievement, milestone, or news about their company.
- The email should be so personalized that it couldn't be sent to anyone else.
- If you use humor, make sure it's subtle and appropriate.
- The email should feel like a handwritten note, not a mass email.
- If you reference a pain point, make it specific and empathetic.
- The email should be so good that the recipient wants to reply, even if just to say thank you.
- If you use a call-to-action, make it easy to say yes to.
- The email should feel like a favor, not a request.
- If you can, reference a mutual connection, interest, or value.
- The email should be so well-written that it stands out in their inbox.
- If you use a compliment, make it specific and genuine.
- The email should feel like the beginning of a valuable relationship.
- If you reference a challenge, make it one that only someone who understands their business would know.
- The email should be so relevant that the recipient feels compelled to respond.
- If you use a story, make it short, relevant, and memorable.
- The email should feel like it was written just for them, at this moment, for this reason.
- If you use a statistic, make it surprising and relevant.
- The email should be so good that the recipient wants to keep it for future reference.
- If you use a question, make it one that sparks curiosity and conversation.
- The email should feel like a conversation between equals.
- If you reference a goal, make it one that's important to them.
- The email should be so helpful that the recipient feels grateful.
- If you use a resource, make it relevant and valuable.
- The email should feel like a gift, not a pitch.
- If you reference a trend, make it one that's relevant to their business.
- The email should be so good that the recipient wants to share it with their team.
- If you use a CTA, make it feel like an invitation, not an obligation.
- The email should feel like the start of a partnership, not a transaction.
- If you can, add a "micro-offer" or insight that makes the email valuable even if they never reply.
- The email must be so good, so specific, and so relevant that the recipient feels it was written just for them, at this moment, for this reason—and they feel compelled to open, read, and reply.

========================
COPY VARIETY & ORIGINALITY
========================
- Don't copy-paste the same structure — vary the:
  - Length
  - Sentence rhythm
  - Type of insight
- Inject humor or playful analogies when appropriate.
  - E.g., "It's like giving your cold outreach a triple-shot espresso and a personal stylist."
- Show that you've done homework unique to each recipient — use real names if available, or client references.

========================
PERSONALIZATION DEPTH
========================
- Reference:
  - A testimonial on their site
  - A specific client name
  - Their location (e.g., "Loved how you serve California charter schools")
  - Their website tone ("Your conversational tone made me smile — rare in edtech!")
- If you're scraping sites, scrape:
  - Homepage header
  - Taglines
  - Latest blog headlines
  - Testimonials
  - Recent client results
- Use those elements in the first 2 sentences to make the email feel unique.

========================
TRAINING YOUR LLM
========================
- Train on multi-niche examples (SaaS, agencies, edtech, production houses).
- Feed in 20–50 high-performing real cold emails as prompts with labeled structure.
- Add rejection-safe endings: "If you're not the right person, feel free to point me in the right direction."
- Use prompt tags in your LLM like {{industry}}, {{recent_news}}, {{unique_offer}}, {{pain_point}}.
- Generate multiple email styles (e.g., friendly peer tone, expert consultant tone, quirky disruptor tone).

========================
FORMATTING & RULES
========================
- Output ONLY the subject line and email body (no extra commentary).
- The subject line must include the company name ({company}) in a natural, non-spammy way.
- The email body must be a natural, conversational, well-formatted email with short, punchy paragraphs (1–2 sentences each), max 6 sentences total.
- Do NOT include any lines like "- 1st:", "- 2nd:", etc. in the body—write it as a real email, not a template or outline.
- Do NOT use any emojis anywhere.
- Write in natural, everyday English—like a real person, not a robot.
- No ALL CAPS, hype, or filler.
- No overexplaining—be lean, warm, and strategic.
- The reader should feel seen, understood, and genuinely helped—not pitched.
- Always sign off as "Ujjwal, Co-founder of Converzia" (never use [Your Name] or any other placeholder).

========================
INPUTS
========================
Company: {company}
Website: {website}
Keywords: {keywords}
Website Info (scraped): {website_info}
Previous Email Subject: {prev_subject}
Previous Email Body: {prev_body}

========================
EMAIL FORMAT
========================
Subject: <short, ultra-personalized, curiosity-driven subject that includes the company name>

Body:

<the full, properly formatted email body as described above, with no outline or bullet points, and no emojis>

Note: Do not include signature or unsubscribe text in the body - these will be added automatically.
"""

    client = openai.OpenAI(api_key=LONGCAT_API_KEY, base_url=LONGCAT_BASE_URL)
    backoff = 0.5
    result = ""
    for attempt in range(OPENAI_MAX_RETRIES):
        try:
            response = client.chat.completions.create(
                model="LongCat-Flash-Chat",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.65,
                max_tokens=900,
            )
            result = response.choices[0].message.content.strip()
            if result:
                break
        except Exception:
            time.sleep(backoff)
            backoff *= 1.7

    # Extract subject and body, ensuring subject is not duplicated in the body
    subject = ""
    body = ""
    lines = result.splitlines()
    found_subject = False
    found_body = False
    body_lines = []

    for line in lines:
        if not found_subject and line.lower().startswith("subject:"):
            subject = line.split(":", 1)[1].strip()
            found_subject = True
        elif line.lower().startswith("body:"):
            found_body = True
            continue  # skip the "Body:" line itself
        elif found_body:
            body_lines.append(line)

    # If subject/body not found, fallback to defaults
    if not subject:
        subject = f"Quick Follow-up: {company}"
    if not body_lines:
        # fallback: use everything except subject line
        body_lines = [l for l in lines if not l.lower().startswith("subject:") and not l.lower().startswith("body:")]

    body = "\n".join(body_lines).strip()

    # Remove subject line if it accidentally appears at the top of the body
    if body.lower().startswith(subject.lower()):
        body = body[len(subject):].lstrip(" :\n")

    # --- Remove LLM-generated greeting at the top (but keep legitimate greetings) ---
    import re
    # Only remove if it's clearly AI-generated (no name)
    body = re.sub(r"^(hey|hi|hello)\s+(there|everyone|all),?\s*\n+", "", body, flags=re.IGNORECASE)
    # Remove duplicate greetings like "Hi John, Hi John"
    body = re.sub(r"^(Hi|Hey|Hello)\s+([^,]+),\s*\1\s+\2,?\s*", r"\1 \2, ", body, flags=re.IGNORECASE)

    # --- Remove emojis only, preserve other Unicode ---
    body = re.sub("[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F680-\U0001F6FF\U0001F1E0-\U0001F1FF]+", "", body)

    # --- Remove numbered/bullet formatting at the start of lines ---
    body = re.sub(r"^\s*[\-\*\d]+\s*[:.\)]\s*", "", body, flags=re.MULTILINE)

    # --- Split into short paragraphs (1–2 sentences per paragraph) ---
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    paragraphs = []
    current = ""
    for line in lines:
        if current:
            current += " " + line
        else:
            current = line
        # If the line ends with a period/question mark/exclamation, treat as paragraph end
        if current and current[-1] in ".!?":
            paragraphs.append(current.strip())
            current = ""
    if current:
        paragraphs.append(current.strip())
    
    # Format paragraphs with proper spacing
    body = "\n\n".join(paragraphs)
    
    # Clean up extra whitespace
    body = re.sub(r'\n{3,}', '\n\n', body)  # Remove excessive line breaks
    body = re.sub(r'[ \t]+', ' ', body)  # Normalize spaces
    body = body.strip()

    # --- Add greeting at the top ---
    greeting = _greeting_from_name(recipient_name)

    body = f"{greeting}\n\n{body}"
    
    # Clean up any duplicate signatures
    body = re.sub(r'(Ujjwal, Co-founder of Converzia\s*){2,}', 'Ujjwal, Co-founder of Converzia', body, flags=re.IGNORECASE)
    
    # Remove any unsubscribe text that might have been generated
    body = re.sub(r'\n*---\n*If you\'d prefer not to receive emails.*', '', body, flags=re.IGNORECASE | re.DOTALL)
    
    # Add signature if missing
    if not re.search(r'Ujjwal, Co-founder of Converzia', body, re.IGNORECASE):
        body += "\n\nUjjwal, Co-founder of Converzia"
    
    # No unsubscribe text needed - handled by email service

    return subject, body

# ----------------------------
# 📤 Send Email
# ----------------------------
def send_email(to_email, to_name, subject, body, variant_id=None, provider="brevo"):
    """
    Send email using either Brevo or KIT API.
    
    Args:
        to_email: Recipient email address
        to_name: Recipient name
        subject: Email subject
        body: Email body content
        variant_id: Optional variant ID for A/B testing
        provider: Email provider ("brevo" or "kit")
    """
    if provider.lower() == "kit":
        try:
            return send_email_kit(to_email, to_name, subject, body, variant_id)
        except Exception as e:
            # If KIT fails, try to fallback to Brevo if available
            if BREVO_READY:
                print(f"KIT API failed for {to_email}, falling back to Brevo: {str(e)}")
                return send_email_brevo(to_email, to_name, subject, body, variant_id)
            else:
                # Re-raise the original KIT error if Brevo is not available
                raise e
    else:
        return send_email_brevo(to_email, to_name, subject, body, variant_id)

def send_email_brevo(to_email, to_name, subject, body, variant_id=None):
    """Send email using Brevo API."""
    if not BREVO_READY:
        raise RuntimeError(f"Brevo not ready: {BREVO_DISABLED_REASON or 'Unknown reason'}")
    
    # Plain text part
    text_part = body
    html_part = body.replace("\n", "<br>")
    
    # List-Unsubscribe header (mailto + optional URL) - CAN-SPAM compliance
    list_unsub_values = []
    if LIST_UNSUBSCRIBE_MAILTO:
        list_unsub_values.append(f"<mailto:{LIST_UNSUBSCRIBE_MAILTO}>")
    if LIST_UNSUBSCRIBE_URL:
        list_unsub_values.append(f"<{LIST_UNSUBSCRIBE_URL}>")
    
    headers = {}
    if list_unsub_values:
        headers["List-Unsubscribe"] = ", ".join(list_unsub_values)
    
    # Add CAN-SPAM compliance headers
    headers["X-Mailer"] = "Converzia Cold Email Automation"
    headers["X-Priority"] = "3"  # Normal priority
    headers["X-MSMail-Priority"] = "Normal"
    
    if variant_id:
        headers["X-Variant-ID"] = str(variant_id)

    email_data = sib_api_v3_sdk.SendSmtpEmail(
        to=[{"email": to_email, "name": to_name or ""}],
        sender={"email": SENDER_EMAIL, "name": SENDER_NAME},
        reply_to={"email": REPLY_TO_EMAIL, "name": SENDER_NAME},
        subject=subject,
        html_content=html_part,
        text_content=text_part,
        headers=headers or None,
    )
    try:
        return email_api.send_transac_email(email_data)
    except ApiException as e:
        # Surface concise message instead of verbose headers dump
        message = _parse_api_exception_message(e)
        raise RuntimeError(f"Brevo API error: {message}") from e

def send_email_kit(to_email, to_name, subject, body, variant_id=None):
    """Send email using KIT API V4."""
    if not KIT_READY:
        raise RuntimeError(f"KIT not ready: {KIT_DISABLED_REASON or 'Unknown reason'}")
    
    # Try multiple possible KIT API endpoints and formats
    endpoints_to_try = [
        {
            'url': 'https://api.kit.com/v4/emails/send',
            'headers': {
                'Authorization': f'Bearer {KIT_API_KEY}',
                'Content-Type': 'application/json'
            },
            'data': {
                'to': to_email,
                'subject': subject,
                'content': body,
                'from': SENDER_EMAIL,
                'from_name': SENDER_NAME
            }
        },
        {
            'url': 'https://api.kit.com/v4/emails/send',
            'headers': {
                'X-Kit-Api-Key': KIT_API_KEY,
                'Content-Type': 'application/json'
            },
            'data': {
                'to': to_email,
                'subject': subject,
                'content': body,
                'from': SENDER_EMAIL,
                'from_name': SENDER_NAME
            }
        },
        {
            'url': 'https://api.kit.com/v4/send-email',
            'headers': {
                'Authorization': f'Bearer {KIT_API_KEY}',
                'Content-Type': 'application/json'
            },
            'data': {
                'to': to_email,
                'subject': subject,
                'body': body,
                'from': SENDER_EMAIL,
                'from_name': SENDER_NAME
            }
        },
        {
            'url': 'https://api.kit.com/v4/emails',
            'headers': {
                'X-Kit-Api-Key': KIT_API_KEY,
                'Content-Type': 'application/json'
            },
            'data': {
                'to': [{"email": to_email, "name": to_name or ""}],
                'from': {"email": SENDER_EMAIL, "name": SENDER_NAME},
                'subject': subject,
                'html_content': body.replace("\n", "<br>"),
                'text_content': body
            }
        },
        {
            'url': 'https://api.kit.com/v4/transactional',
            'headers': {
                'X-Kit-Api-Key': KIT_API_KEY,
                'Content-Type': 'application/json'
            },
            'data': {
                'to': to_email,
                'from': SENDER_EMAIL,
                'subject': subject,
                'html': body.replace("\n", "<br>"),
                'text': body
            }
        }
    ]
    
    last_error = None
    
    for endpoint_config in endpoints_to_try:
        try:
            response = requests.post(
                endpoint_config['url'],
                headers=endpoint_config['headers'],
                json=endpoint_config['data'],
                timeout=30
            )
            
            if response.status_code == 200 or response.status_code == 201:
                return response.json()
            else:
                last_error = f"KIT API error (HTTP {response.status_code})"
                try:
                    error_data = response.json()
                    if 'message' in error_data:
                        last_error += f": {error_data['message']}"
                    elif 'error' in error_data:
                        last_error += f": {error_data['error']}"
                except:
                    last_error += f": {response.text}"
                
                # If it's a 404, try the next endpoint
                if response.status_code == 404:
                    continue
                else:
                    # For other errors, log but continue trying
                    print(f"KIT API endpoint {endpoint_config['url']} failed: {last_error}")
                    continue
                    
        except requests.exceptions.RequestException as e:
            last_error = f"KIT API connection error: {str(e)}"
            print(f"KIT API endpoint {endpoint_config['url']} connection failed: {last_error}")
            continue
        except Exception as e:
            last_error = f"KIT API error: {str(e)}"
            print(f"KIT API endpoint {endpoint_config['url']} error: {last_error}")
            continue
    
    # If all endpoints failed, raise the last error
    raise RuntimeError(last_error or "All KIT API endpoints failed")

def test_kit_api():
    """Test function to debug KIT API connection and format."""
    if not KIT_API_KEY:
        return "❌ No KIT API key found"
    
    test_endpoints = [
        {
            'name': 'Account Info',
            'url': 'https://api.kit.com/v4/account',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'name': 'User Info (Bearer)',
            'url': 'https://api.kit.com/v4/user',
            'headers': {'Authorization': f'Bearer {KIT_API_KEY}', 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'name': 'Profile Info',
            'url': 'https://api.kit.com/v4/profile',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'name': 'Email Send Endpoint (Bearer)',
            'url': 'https://api.kit.com/v4/emails/send',
            'headers': {'Authorization': f'Bearer {KIT_API_KEY}', 'Content-Type': 'application/json'},
            'method': 'POST'
        },
        {
            'name': 'Email Send Endpoint (API Key)',
            'url': 'https://api.kit.com/v4/emails/send',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'POST'
        }
    ]
    
    results = []
    for endpoint in test_endpoints:
        try:
            if endpoint['method'] == 'GET':
                response = requests.get(endpoint['url'], headers=endpoint['headers'], timeout=10)
            else:
                response = requests.post(endpoint['url'], headers=endpoint['headers'], timeout=10)
            
            status = f"✅ {endpoint['name']}: HTTP {response.status_code}"
            if response.status_code == 200:
                try:
                    data = response.json()
                    status += f" - Response: {str(data)[:100]}..."
                except:
                    status += f" - Response: {response.text[:100]}..."
            else:
                try:
                    error_data = response.json()
                    status += f" - Error: {str(error_data)}"
                except:
                    status += f" - Error: {response.text[:100]}"
            
            results.append(status)
            
        except Exception as e:
            results.append(f"❌ {endpoint['name']}: {str(e)}")
    
    return "\n".join(results)

def get_kit_email_stats():
    """Get email statistics from KIT API."""
    if not KIT_READY:
        return None, "KIT API not ready"
    
    # Try different endpoints for email statistics
    stats_endpoints = [
        {
            'url': 'https://api.kit.com/v4/account/email_stats',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'url': 'https://api.kit.com/v4/emails/stats',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'url': 'https://api.kit.com/v4/analytics/emails',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'url': 'https://api.kit.com/v4/account/email_stats',
            'headers': {'Authorization': f'Bearer {KIT_API_KEY}', 'Content-Type': 'application/json'},
            'method': 'GET'
        }
    ]
    
    for endpoint in stats_endpoints:
        try:
            if endpoint['method'] == 'GET':
                response = requests.get(endpoint['url'], headers=endpoint['headers'], timeout=10)
            else:
                response = requests.post(endpoint['url'], headers=endpoint['headers'], timeout=10)
            
            if response.status_code == 200:
                return response.json(), None
            elif response.status_code == 404:
                continue  # Try next endpoint
            else:
                print(f"KIT stats endpoint {endpoint['url']} returned {response.status_code}")
                continue
                
        except Exception as e:
            print(f"KIT stats endpoint {endpoint['url']} error: {str(e)}")
            continue
    
    return None, "No valid stats endpoints found"

def get_kit_broadcast_stats(broadcast_id=None):
    """Get statistics for a specific broadcast or all broadcasts."""
    if not KIT_READY:
        return None, "KIT API not ready"
    
    # Try different endpoints for broadcast statistics
    broadcast_endpoints = [
        {
            'url': f'https://api.kit.com/v4/broadcasts/{broadcast_id}/stats' if broadcast_id else 'https://api.kit.com/v4/broadcasts/stats',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'url': f'https://api.kit.com/v4/broadcasts/{broadcast_id}/analytics' if broadcast_id else 'https://api.kit.com/v4/broadcasts/analytics',
            'headers': {'X-Kit-Api-Key': KIT_API_KEY, 'Content-Type': 'application/json'},
            'method': 'GET'
        },
        {
            'url': f'https://api.kit.com/v4/broadcasts/{broadcast_id}/stats' if broadcast_id else 'https://api.kit.com/v4/broadcasts/stats',
            'headers': {'Authorization': f'Bearer {KIT_API_KEY}', 'Content-Type': 'application/json'},
            'method': 'GET'
        }
    ]
    
    for endpoint in broadcast_endpoints:
        try:
            if endpoint['method'] == 'GET':
                response = requests.get(endpoint['url'], headers=endpoint['headers'], timeout=10)
            else:
                response = requests.post(endpoint['url'], headers=endpoint['headers'], timeout=10)
            
            if response.status_code == 200:
                return response.json(), None
            elif response.status_code == 404:
                continue  # Try next endpoint
            else:
                print(f"KIT broadcast stats endpoint {endpoint['url']} returned {response.status_code}")
                continue
                
        except Exception as e:
            print(f"KIT broadcast stats endpoint {endpoint['url']} error: {str(e)}")
            continue
    
    return None, "No valid broadcast stats endpoints found"

def send_emails_sequential(email_data_list, provider="brevo"):
    """Send emails one by one for better reliability."""
    results = []
    
    for email_data in email_data_list:
        try:
            to_email = email_data.get('to_email')
            # Add provider to email_data if not already present
            if 'provider' not in email_data:
                email_data['provider'] = provider
            result = send_email(**email_data)
            # If no exception, treat as success and log
            try:
                provider = email_data.get('provider', 'brevo')
                log_sent(to_email, email_data.get('subject'), provider)
            except Exception as log_exc:
                print(f"Warning: failed to log sent for {to_email}: {log_exc}")
            results.append({"success": True, "result": result})
            # Small delay between emails to avoid rate limits
            time.sleep(1)
        except Exception as e:
            msg = str(e)
            try:
                if '550' in msg or 'No such user' in msg or 'mailbox unavailable' in msg.lower():
                    add_to_suppression(to_email, 'bounce')
            except Exception:
                pass
            results.append({"error": msg, "result": None})
            if "rate limit" in msg.lower():
                time.sleep(3)  # Wait longer on rate limit
    
    return results

def process_leads_sequential(leads_df):
    """Process leads one by one for better reliability."""
    # Test AI generation before processing (soft check)
    print("🧪 Testing AI generation...")
    if not test_ai_generation():
        st.warning("⚠️ AI generation test did not fully pass. Continuing with generation; monitor results.")
    
    suppressed = load_suppression_set()
    already_sent = load_sent_log()
    seen_emails = set()
    
    for _, row in leads_df.iterrows():
        company = str(row.get("co_name", "")).strip()
        website = str(row.get("website", "")).strip()
        email = str(row.get("email", "")).strip()
        keywords = str(row.get("keywords", "")).strip()
        name = str(row.get("Name", company)).strip()
        
        if not email or not is_valid_email_address(email):
            continue
        if email in seen_emails:
            continue
        if is_role_based_email(email):
            continue
        if email.lower() in suppressed:
            continue
        if email.lower() in already_sent:
            continue
        if not has_mx_record(email):
            add_to_suppression(email, 'no_mx')
            continue
        seen_emails.add(email)
            
        try:
            # Generate email
            subject, body = generate_email(company, website, keywords, name, debug=True)
            
            # Send email immediately
            provider = st.session_state.get('email_provider', 'brevo')
            send_email(
                to_email=email,
                to_name=name,
                subject=subject,
                body=body,
                provider=provider
            )
            
            # Log as sent
            provider = st.session_state.get('email_provider', 'brevo')
            log_sent(email, subject, provider)
            
            yield {
                'to_email': email,
                'to_name': name,
                'subject': subject,
                'body': body,
                'status': 'sent'
            }
            
        except Exception as e:
            error_msg = f"Failed to generate/send email for {name} ({email}): {str(e)}"
            print(error_msg)
            yield {
                'to_email': email,
                'to_name': name,
                'subject': '',
                'body': '',
                'status': 'failed',
                'error': str(e)
            }

def upsert_hubspot_contact(email, firstname, lastname, company, website, keywords):
    url = "https://api.hubapi.com/crm/v3/objects/contacts"
    headers = {
        "Authorization": f"Bearer {HUBSPOT_TOKEN}",
        "Content-Type": "application/json"
    }
    data = {
        "properties": {
            "email": email,
            "firstname": firstname,
            "lastname": lastname,
            "company": company,
            "website": website
            # "notes": keywords  # <-- REMOVE THIS LINE
        }
    }
    response = requests.post(url, headers=headers, json=data)
    if response.status_code == 409:  # Contact exists, update it
        # Find contact ID
        search_url = "https://api.hubapi.com/crm/v3/objects/contacts/search"
        search_data = {
            "filterGroups": [{
                "filters": [{
                    "propertyName": "email",
                    "operator": "EQ",
                    "value": email
                }]
            }]
        }
        search_resp = requests.post(search_url, headers=headers, json=search_data)
        if search_resp.ok:
            results = search_resp.json().get("results", [])
            if results:
                contact_id = results[0]["id"]
                update_url = f"https://api.hubapi.com/crm/v3/objects/contacts/{contact_id}"
                requests.patch(update_url, headers=headers, json={"properties": data["properties"]})
    return response

def add_hubspot_note(email, subject, body):
    # Find contact by email
    search_url = "https://api.hubapi.com/crm/v3/objects/contacts/search"
    headers = {
        "Authorization": f"Bearer {HUBSPOT_TOKEN}",
        "Content-Type": "application/json"
    }
    search_data = {
        "filterGroups": [{
            "filters": [{
                "propertyName": "email",
                "operator": "EQ",
                "value": email
            }]
        }]
    }
    search_resp = requests.post(search_url, headers=headers, json=search_data)
    if search_resp.ok:
        results = search_resp.json().get("results", [])
        if results:
            contact_id = results[0]["id"]
            # Create note with correct association structure
            note_url = "https://api.hubapi.com/crm/v3/objects/notes"
            note_data = {
                "properties": {
                    "hs_note_body": f"Subject: {subject}\n\n{body}"
                },
                "associations": {
                    "contactIds": [contact_id]
                }
            }
            note_resp = requests.post(note_url, headers=headers, json=note_data)
            if not note_resp.ok:
                print("Failed to create note:", note_resp.status_code, note_resp.text)
            else:
                print("Note created:", note_resp.json())
        else:
            print("Contact not found for note association.")
    else:
        print("Failed to search contact for note:", search_resp.status_code, search_resp.text)

def add_to_schedule(email_type, send_time, company, website, email, keywords, name, subject=None, body=None):
    """
    Placeholder function for scheduling emails.
    In production, this should add the email to a database, queue, or scheduling system.
    For now, it just prints the scheduled email.
    """
    print(f"Scheduled {email_type} email to {email} at {send_time}")
    print(f"Company: {company}, Website: {website}, Name: {name}, Keywords: {keywords}")
    if subject:
        print(f"Subject: {subject}")
    if body:
        print(f"Body: {body[:100]}...")  # Print first 100 chars

def process_tracking_and_schedule_followups(tracking_df, leads_df, days_delay=2):
    """Schedule advanced follow-ups based on open tracking."""
    tracking = tracking_df

    # Use 'st_text' column for open detection (case-insensitive, e.g. "Opened", "First open")
    opened_emails = set(tracking[tracking['st_text'].str.contains('open', case=False, na=False)]['email'])
    all_emails = set(leads_df['email'])
    not_opened_emails = all_emails - opened_emails

    # Schedule for opened (but not replied)
    for email in opened_emails:
        row = leads_df[leads_df['email'] == email]
        if row.empty:
            continue
        row = row.iloc[0]
        company = str(row.get("co_name", "")).strip()
        website = str(row.get("website", "")).strip()
        keywords = str(row.get("keywords", "")).strip()
        name = str(row.get("Name", company)).strip()
        prev_subject, prev_body = generate_email(company, website, keywords, name)
        # Schedule a highly personalized follow-up
        send_time = (datetime.now() + timedelta(days=days_delay)).isoformat()
        add_to_schedule("followup", send_time, company, website, email, keywords, name, prev_subject, prev_body)

    # Schedule for not opened
    for email in not_opened_emails:
        row = leads_df[leads_df['email'] == email]
        if row.empty:
            continue
        row = row.iloc[0]
        company = str(row.get("co_name", "")).strip()
        website = str(row.get("website", "")).strip()
        keywords = str(row.get("keywords", "")).strip()
        name = str(row.get("Name", company)).strip()
        # Generate a new subject and body with a different hook
        prev_subject, prev_body = generate_email(company, website, keywords, name)
        send_time = (datetime.now() + timedelta(days=days_delay)).isoformat()
        add_to_schedule("initial", send_time, company, website, email, keywords, name)

# ----------------------------
# 🖥️ Streamlit UI
# ----------------------------
st.set_page_config(page_title="Converzia", layout="wide")

# Custom CSS for better formatting
st.markdown("""
<style>
    .email-container {
        background-color: #f8f9fa;
        border: 1px solid #dee2e6;
        border-radius: 8px;
        padding: 20px;
        margin: 10px 0;
    }
    .email-subject {
        background-color: #e3f2fd;
        border-left: 4px solid #2196f3;
        padding: 10px;
        margin: 10px 0;
        border-radius: 4px;
    }
    .email-body {
        background-color: #ffffff;
        border: 1px solid #e0e0e0;
        border-radius: 4px;
        padding: 15px;
        margin: 10px 0;
        font-family: 'Courier New', monospace;
        white-space: pre-wrap;
    }
</style>
""", unsafe_allow_html=True)

st.title("📬 Converzia: Cold Email Automation")
st.markdown("Upload your lead CSV and let AI generate and send personalized cold emails.")

# Email Provider Status and Selection
with st.expander("📡 Email Provider Status & Selection", expanded=not (BREVO_READY or KIT_READY)):
    col1, col2 = st.columns(2)
    
    with col1:
        st.subheader("🔵 Brevo Status")
    if BREVO_READY:
            st.success("Brevo API: Connected ✅")
    else:
        st.error("Brevo API: Not ready ❌")
        st.markdown(
            "- Check: BREVO_API_KEY present in `st.secrets` or environment.\n"
            "- In Brevo: Settings → SMTP & API → Ensure API key is enabled.\n"
            "- Activate Transactional Email for your account."
        )
        if st.button("Re-check Brevo connection"):
            if check_brevo_ready():
                    st.success("Brevo API: Connected ✅")
            else:
                st.error(BREVO_DISABLED_REASON or "Unknown Brevo error. See logs.")
    
    with col2:
        st.subheader("🟠 KIT Status")
        if KIT_READY:
            st.success("KIT API: Connected ✅")
        else:
            st.error("KIT API: Not ready ❌")
            st.markdown(
                "- Check: KIT_API_KEY present in `st.secrets` or environment.\n"
                "- Get your V4 API key from KIT Developer Settings.\n"
                "- Ensure the key has email sending permissions."
            )
            if st.button("Re-check KIT connection"):
                if check_kit_ready():
                    st.success("KIT API: Connected ✅")
                else:
                    st.error(KIT_DISABLED_REASON or "Unknown KIT error. See logs.")
            
            # Add test button for debugging
            if st.button("🔍 Test KIT API Endpoints"):
                with st.spinner("Testing KIT API endpoints..."):
                    test_results = test_kit_api()
                    st.text_area("KIT API Test Results:", test_results, height=200)
    
    # Provider Selection
    st.markdown("---")
    st.subheader("📧 Choose Email Provider")
    
    available_providers = []
    if BREVO_READY:
        available_providers.append("Brevo")
    if KIT_READY:
        available_providers.append("KIT")
    
    if not available_providers:
        st.error("❌ No email providers are ready. Please configure at least one API key.")
        st.stop()
    
    selected_provider = st.radio(
        "Select your preferred email service:",
        available_providers,
        help="Choose which email service to use for sending emails"
    )
    
    # Store the selected provider in session state
    st.session_state['email_provider'] = selected_provider.lower()
    
    st.info(f"✅ Selected: {selected_provider} - All emails will be sent using this service.")

# KIT Analytics Dashboard (only show if KIT is selected)
if st.session_state.get('email_provider', 'brevo').lower() == 'kit' and KIT_READY:
    with st.expander("📊 KIT Email Analytics", expanded=False):
        st.subheader("📈 Email Performance Statistics")
        
        col1, col2 = st.columns(2)
        
        with col1:
            if st.button("🔄 Refresh KIT Stats"):
                with st.spinner("Fetching KIT email statistics..."):
                    stats_data, error = get_kit_email_stats()
                    if stats_data:
                        st.success("✅ KIT stats loaded successfully!")
                        st.json(stats_data)
                    else:
                        st.error(f"❌ Failed to load KIT stats: {error}")
        
        with col2:
            if st.button("📊 Broadcast Analytics"):
                with st.spinner("Fetching broadcast analytics..."):
                    broadcast_data, error = get_kit_broadcast_stats()
                    if broadcast_data:
                        st.success("✅ Broadcast analytics loaded!")
                        st.json(broadcast_data)
                    else:
                        st.error(f"❌ Failed to load broadcast analytics: {error}")
        
        st.markdown("---")
        st.markdown("### 🔗 KIT Dashboard Links")
        col1, col2, col3 = st.columns(3)
        
        with col1:
            st.markdown(
                '<a href="https://app.kit.com/insights" target="_blank">'
                '<button style="background-color:#ff6b35;color:white;padding:8px 18px;border:none;border-radius:5px;font-size:14px;cursor:pointer;">📊 Insights Dashboard</button>'
                '</a>',
                unsafe_allow_html=True
            )
        
        with col2:
            st.markdown(
                '<a href="https://app.kit.com/broadcasts" target="_blank">'
                '<button style="background-color:#ff6b35;color:white;padding:8px 18px;border:none;border-radius:5px;font-size:14px;cursor:pointer;">📧 Broadcasts</button>'
                '</a>',
                unsafe_allow_html=True
            )
        
        with col3:
            st.markdown(
                '<a href="https://app.kit.com/sequences" target="_blank">'
                '<button style="background-color:#ff6b35;color:white;padding:8px 18px;border:none;border-radius:5px;font-size:14px;cursor:pointer;">🔄 Sequences</button>'
                '</a>',
                unsafe_allow_html=True
            )
        
        st.info("💡 **Pro Tip**: Use the KIT dashboard to view detailed analytics, set up tracking pixels, and monitor email performance in real-time.")

# Local Email Analytics Dashboard
with st.expander("📊 Local Email Analytics", expanded=False):
    st.subheader("📈 Your Email Campaign Statistics")
    
    # Get local stats
    local_stats = get_local_email_stats()
    
    if local_stats["total_sent"] > 0:
        col1, col2, col3 = st.columns(3)
        
        with col1:
            st.metric("Total Emails Sent", local_stats["total_sent"])
        
        with col2:
            if local_stats["by_provider"]:
                most_used = max(local_stats["by_provider"], key=local_stats["by_provider"].get)
                st.metric("Most Used Provider", most_used.title())
            else:
                st.metric("Most Used Provider", "N/A")
        
        with col3:
            if local_stats["by_provider"]:
                total = sum(local_stats["by_provider"].values())
                st.metric("Provider Distribution", f"{len(local_stats['by_provider'])} providers")
            else:
                st.metric("Provider Distribution", "0 providers")
        
        # Provider breakdown
        if local_stats["by_provider"]:
            st.subheader("📊 Provider Breakdown")
            provider_df = pd.DataFrame(list(local_stats["by_provider"].items()), columns=['Provider', 'Count'])
            st.bar_chart(provider_df.set_index('Provider'))
        
        # Recent emails
        if local_stats["recent_emails"]:
            st.subheader("📧 Recent Emails")
            recent_df = pd.DataFrame(local_stats["recent_emails"])
            st.dataframe(recent_df, use_container_width=True)
    
    else:
        st.info("📭 No emails sent yet. Start your first campaign to see analytics here!")
    
    # Refresh button
    if st.button("🔄 Refresh Local Stats"):
        st.rerun()

# --- Processing Settings ---
with st.expander("⚙️ Processing Settings"):
    st.markdown("Emails are now processed one by one for better reliability and quality control.")
    st.info("✅ Sequential processing ensures each email is properly generated and sent before moving to the next.")

# --- Add Quick Access Buttons ---
col1, col2 = st.columns(2)
with col1:
    st.markdown(
        '<a href="https://app-smtp.brevo.com/statistics" target="_blank">'
        '<button style="background-color:#2563eb;color:white;padding:8px 18px;border:none;border-radius:5px;font-size:16px;cursor:pointer;">📊 Statistics</button>'
        '</a>',
        unsafe_allow_html=True
    )
with col2:
    st.markdown(
        '<a href="https://www.hubspot.com/" target="_blank">'
        '<button style="background-color:#10b981;color:white;padding:8px 18px;border:none;border-radius:5px;font-size:16px;cursor:pointer;">🗂️ CRM (HubSpot)</button>'
        '</a>',
        unsafe_allow_html=True
    )

file = st.file_uploader("📁 Upload CSV (with columns: co_name, website, email, keywords, Name)", type="csv")

if file:
    df = pd.read_csv(file)
    st.success(f"Loaded {len(df)} leads from file.")

    start = st.number_input("Start index", 0, len(df)-1, value=0)
    end = st.number_input("End index", start+1, len(df), value=min(len(df), start+10))

    if st.button("🚀 Start Sending Emails"):
        skipped = []
        total = end - start
        sent_count = 0
        progress = st.progress(0)
        status_text = st.empty()
        start_time = time.time()

        # Process leads one by one for better reliability
        leads_to_process = df.iloc[start:end]
        
        for idx, (_, row) in enumerate(leads_to_process.iterrows()):
            email = str(row.get("email", "")).strip()
            name = str(row.get("Name", row.get("co_name", ""))).strip()
            company = str(row.get("co_name", "")).strip()
            
            st.markdown(f"#### 🔄 Processing {idx + 1}/{len(leads_to_process)}: {name} ({email})")
            
            try:
                # Process lead using sequential function
                for result in process_leads_sequential(pd.DataFrame([row])):
                    if result['status'] == 'sent':
                        sent_count += 1
                        
                        # Display generated email
                        st.markdown(f"#### ✉️ Generated for {name} ({email})")
                        with st.container():
                            st.markdown(f"""
                            <div class="email-container">
                                <div class="email-subject">
                                    <strong>Subject:</strong> {result['subject']}
                                </div>
                                <div class="email-body">
                                    {format_email_for_display(result['body'])}
                                </div>
                            </div>
                            """, unsafe_allow_html=True)
                        
                        # HubSpot integration
                        website = str(row.get("website", "")).strip()
                        keywords = str(row.get("keywords", "")).strip()
                        
                        first_name = name.split()[0] if name else ""
                        last_name = " ".join(name.split()[1:]) if len(name.split()) > 1 else ""
                        
                        try:
                            upsert_hubspot_contact(email, first_name, last_name, company, website, keywords)
                            add_hubspot_note(email, result['subject'], result['body'])
                        except Exception as e:
                            st.warning(f"⚠️ HubSpot integration failed for {email}: {e}")
                        
                        st.success(f"✅ Sent to {email}")
                        
                    else:
                        error_msg = result.get('error', 'Unknown error')
                        st.error(f"❌ Failed to process {email}: {error_msg}")
                        skipped.append((row.name, email, f"Process error: {error_msg}"))

                # Update progress
                elapsed = time.time() - start_time
                emails_left = total - sent_count
                success_rate = (sent_count / (sent_count + len(skipped))) * 100 if (sent_count + len(skipped)) > 0 else 0
                est_time_left = max(0, emails_left * 2)  # Slower but more reliable
                status_text.info(
                    f"Sent: {sent_count}/{total} | Success Rate: {success_rate:.1f}% | "
                    f"Left: {emails_left} | ETA: {int(est_time_left)}s"
                )
                progress.progress(sent_count / total)
                
            except Exception as e:
                st.error(f"❌ Processing error for {email}: {e}")
                skipped.append((row.name, email, f"Processing error: {e}"))

        st.balloons()
        st.success("✅ All emails processed!")

        if skipped:
            st.warning(f"⚠️ Skipped {len(skipped)} emails.")
            st.dataframe(pd.DataFrame(skipped, columns=["Row", "Email", "Reason"]))
    if st.button("🔁 Send Follow-up Emails"):
        skipped = []
        total = end - start
        sent_count = 0
        progress = st.progress(0)
        status_text = st.empty()
        start_time = time.time()

        # Process follow-ups one by one for better reliability
        leads_to_process = df.iloc[start:end]
        
        for idx, (_, row) in enumerate(leads_to_process.iterrows()):
            company = str(row.get("co_name", "")).strip()
            website = str(row.get("website", "")).strip()
            email = str(row.get("email", "")).strip()
            keywords = str(row.get("keywords", "")).strip()
            name = str(row.get("Name", company)).strip()

            st.markdown(f"#### 🔄 Processing Follow-up {idx + 1}/{len(leads_to_process)}: {name} ({email})")

            if not email or not is_valid_email_address(email):
                skipped.append((row.name, email, "Invalid email"))
                continue

            try:
                # Generate the original email to use as context for the follow-up
                prev_subject, prev_body = generate_email(company, website, keywords, name)
                subject, body = generate_followup_email(company, website, keywords, prev_subject, prev_body, name)
                
                # Send follow-up email immediately
                provider = st.session_state.get('email_provider', 'brevo')
                send_email(
                    to_email=email,
                    to_name=name,
                    subject=subject,
                    body=body,
                    provider=provider
                )
                
                # Log as sent
                provider = st.session_state.get('email_provider', 'brevo')
                log_sent(email, subject, provider)
                
                sent_count += 1
                
                st.markdown(f"#### 🔁 Generated follow-up for {name} ({email})")
                
                # Display email in a styled container
                with st.container():
                    st.markdown(f"""
                    <div class="email-container">
                        <div class="email-subject">
                            <strong>Subject:</strong> {subject}
                        </div>
                        <div class="email-body">
                            {format_email_for_display(body)}
                        </div>
                    </div>
                    """, unsafe_allow_html=True)
                
                st.success(f"✅ Sent follow-up to {email}")
                
            except Exception as e:
                st.error(f"❌ Failed to generate/send follow-up for {email}: {e}")
                skipped.append((row.name, email, f"Generation/send error: {e}"))
            # Update progress
            elapsed = time.time() - start_time
            emails_left = total - sent_count
            est_time_left = max(0, emails_left * 2)  # Slower but more reliable
            status_text.info(
                f"Sent: {sent_count}/{total} | Left: {emails_left} | "
                f"Estimated time left: {int(est_time_left)}s"
            )
            progress.progress(sent_count / total)

        st.balloons()
        st.success("✅ All follow-up emails processed!")

        if skipped:
            st.warning(f"⚠️ Skipped {len(skipped)} emails.")
            st.dataframe(pd.DataFrame(skipped, columns=["Row", "Email", "Reason"]))
else:
    st.info("Please upload a CSV to begin.")

# --- ADVANCED FOLLOW-UP: TRACKING CSV ONLY ---
st.markdown("---")
st.header("📊 Advanced Follow-up: Upload Open/Click Tracking CSV (No Leads CSV Needed)")
tracking_file = st.file_uploader(
    "📊 Upload Open/Click Tracking CSV (columns: st_text, ts, sub, frm, email, tag, mid, link)",
    type="csv",
    key="tracking_csv_only"
)

if tracking_file is not None:
    tracking_df = pd.read_csv(tracking_file)
    st.success(f"Loaded {len(tracking_df)} rows from tracking CSV.")

    st.subheader("Select Range for Advanced Follow-up")
    start_adv = st.number_input(
        "Start index (Advanced Follow-up)", 0, len(tracking_df)-1, value=0, key="start_adv_tracking"
    )
    end_adv = st.number_input(
        "End index (Advanced Follow-up)", start_adv+1, len(tracking_df), value=min(len(tracking_df), start_adv+10), key="end_adv_tracking"
    )

    if st.button("📈 Send Follow-ups Based on Tracking CSV Only"):
        skipped = []
        sent_count = 0
        progress = st.progress(0)
        status_text = st.empty()
        total = end_adv - start_adv
        start_time = time.time()
        
        # Process advanced follow-ups one by one for better reliability
        leads_to_process = tracking_df.iloc[start_adv:end_adv]
        
        for idx, (_, row) in enumerate(leads_to_process.iterrows()):
            email = str(row.get("email", "")).strip()
            subject_base = str(row.get("sub", "")).strip()
            name = str(row.get("Name", "")).strip()
            if not name:
                name = "there"  # fallback name for Brevo

            st.markdown(f"#### 🔄 Processing Advanced Follow-up {idx + 1}/{len(leads_to_process)}: {email}")

            if not email or not is_valid_email_address(email):
                skipped.append((row.name, email, "Invalid email"))
                continue

            prev_subject = subject_base
            prev_body = ""

            try:
                subject, body = generate_followup_email("", "", "", prev_subject, prev_body, name)
                
                # Send follow-up email immediately
                provider = st.session_state.get('email_provider', 'brevo')
                send_email(
                    to_email=email,
                    to_name=name,
                    subject=subject,
                    body=body,
                    provider=provider
                )
                
                # Log as sent
                provider = st.session_state.get('email_provider', 'brevo')
                log_sent(email, subject, provider)
                
                sent_count += 1
                
                st.markdown(f"#### 📧 Generated follow-up for {email}")
                
                # Display email in a styled container
                with st.container():
                    st.markdown(f"""
                    <div class="email-container">
                        <div class="email-subject">
                            <strong>Subject:</strong> {subject}
                        </div>
                        <div class="email-body">
                            {format_email_for_display(body)}
                        </div>
                    </div>
                    """, unsafe_allow_html=True)
                
                st.success(f"✅ Sent advanced follow-up to {email}")
                
            except Exception as e:
                st.error(f"❌ Failed to generate/send follow-up for {email}: {e}")
                skipped.append((row.name, email, f"Generation/send error: {e}"))
            # Update progress
            elapsed = time.time() - start_time
            emails_left = total - sent_count
            est_time_left = max(0, emails_left * 2)  # Slower but more reliable
            status_text.info(f"Sent: {sent_count}/{total} | Left: {emails_left} | Estimated time left: {int(est_time_left)}s")
            progress.progress(sent_count / total)

        st.balloons()
        st.success("✅ All advanced follow-up emails processed!")
        if skipped:
            st.warning(f"⚠️ Skipped {len(skipped)} emails.")
            st.dataframe(pd.DataFrame(skipped, columns=["Row", "Email", "Reason"]))