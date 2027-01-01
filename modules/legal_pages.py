"""Public Privacy Policy, Terms & Conditions, and Data Deletion pages for assistent.edgetec.org.

Designed to satisfy Google OAuth Verification (YouTube API Services) and Meta App Review
(Facebook Pages, Reels, Instagram, WhatsApp Business Cloud API).
"""

from __future__ import annotations

DOMAIN = "https://assistent.edgetec.org"
APP_NAME = "Edge Assistant Pro"
ORG_NAME = "EdgeTec"
CONTACT_EMAIL = "mizanurrahmanedge@outlook.com"
LAST_UPDATED = "January 1, 2027"

_BASE_STYLE = """
<style>
  :root { color-scheme: light dark; }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    background: #F4F7FB;
    color: #0F172A;
    line-height: 1.65;
  }
  @media (prefers-color-scheme: dark) {
    body { background: #0B0F1A; color: #E2E8F0; }
    .card { background: #111827 !important; border-color: rgba(148,163,184,0.18) !important; }
    h1, h2 { color: #F8FAFC !important; }
    .muted { color: #94A3B8 !important; }
    a { color: #60A5FA !important; }
    .nav { border-color: rgba(148,163,184,0.16) !important; }
  }
  .wrap { max-width: 820px; margin: 0 auto; padding: 36px 20px 64px; }
  .nav {
    display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap;
    gap: 12px; padding-bottom: 18px; margin-bottom: 24px;
    border-bottom: 1px solid rgba(15,23,42,0.10);
  }
  .brand { font-weight: 800; font-size: 1.08rem; color: #1D4ED8; text-decoration: none; }
  .nav-links { display: flex; gap: 16px; font-size: 0.92rem; }
  .nav-links a { color: #2563EB; text-decoration: none; font-weight: 600; }
  .nav-links a:hover { text-decoration: underline; }
  .card {
    background: #FFFFFF;
    border: 1px solid rgba(15,23,42,0.10);
    border-radius: 18px;
    padding: 32px 28px;
    box-shadow: 0 12px 32px rgba(15,23,42,0.06);
  }
  h1 { margin: 0 0 8px; font-size: 1.8rem; color: #0F172A; }
  h2 { margin: 26px 0 10px; font-size: 1.15rem; color: #0F172A; }
  p, li { font-size: 0.96rem; }
  ul { padding-left: 20px; }
  .muted { color: #64748B; font-size: 0.88rem; margin-bottom: 20px; }
  a { color: #1D4ED8; }
  footer { margin-top: 28px; text-align: center; font-size: 0.85rem; color: #64748B; }
</style>
"""


def _page_shell(title: str, body_html: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title} — {APP_NAME}</title>
  {_BASE_STYLE}
</head>
<body>
  <div class="wrap">
    <nav class="nav">
      <a class="brand" href="{DOMAIN}/">{APP_NAME} ({ORG_NAME})</a>
      <div class="nav-links">
        <a href="{DOMAIN}/privacy">Privacy Policy</a>
        <a href="{DOMAIN}/terms">Terms &amp; Conditions</a>
        <a href="{DOMAIN}/data-deletion">Data Deletion</a>
      </div>
    </nav>
    <main class="card">
      {body_html}
    </main>
    <footer>&copy; 2027 {ORG_NAME} &middot; <a href="{DOMAIN}">{DOMAIN}</a> &middot; Contact: <a href="mailto:{CONTACT_EMAIL}">{CONTACT_EMAIL}</a></footer>
  </div>
</body>
</html>"""


def render_privacy_policy() -> str:
    body = f"""
    <h1>Privacy Policy</h1>
    <div class="muted">Last updated: {LAST_UPDATED} &middot; Domain: <a href="{DOMAIN}">{DOMAIN}</a></div>

    <p>{APP_NAME}, operated by {ORG_NAME} (&ldquo;we&rdquo;, &ldquo;our&rdquo;, or &ldquo;us&rdquo;), provides an automated content creation, publishing, analytics, and AI voice assistant platform hosted at <a href="{DOMAIN}">{DOMAIN}</a>. This Privacy Policy explains how we collect, use, store, and protect your information when you use our application and connect third-party accounts such as Google/YouTube and Meta (Facebook, Instagram, WhatsApp).</p>

    <h2>1. Information We Collect</h2>
    <ul>
      <li><strong>Account &amp; Authentication Tokens:</strong> OAuth 2.0 access and refresh tokens granted when you authorize YouTube, Facebook Pages, Instagram, TikTok, or WhatsApp Business APIs.</li>
      <li><strong>Channel &amp; Page Content/Metrics:</strong> Public video metadata, performance analytics (views, watch time, retention, impressions, engagement), comments, and messages retrieved solely for the channels and Pages you explicitly authorize.</li>
      <li><strong>User-Provided Inputs:</strong> Scripts, voice recordings, media assets, reminders, and business preferences you submit to generate content or interact with {APP_NAME}.</li>
      <li><strong>Technical Logs:</strong> Minimal server error and security logs required to keep {DOMAIN} reliable and protected.</li>
    </ul>

    <h2>2. How We Use Your Information</h2>
    <ul>
      <li>Generate, render, and publish videos, Reels, and posts to your authorized YouTube and Facebook/Instagram accounts at your direction.</li>
      <li>Fetch performance analytics to generate automated self-learning recommendations and executive reports.</li>
      <li>Assist with replying to comments and direct messages on your connected Pages and channels.</li>
      <li>Provide real-time voice and text assistance inside {APP_NAME}.</li>
    </ul>

    <h2>3. Google API Services User Data Policy (Limited Use Disclosure)</h2>
    <p>{APP_NAME}&rsquo;s use and transfer to any other app of information received from Google APIs adheres to the <a href="https://developers.google.com/terms/api-services-user-data-policy" target="_blank" rel="noopener">Google API Services User Data Policy</a>, including the Limited Use requirements. We do not sell Google user data, do not use it for serving advertisements, and do not share it with third parties except as necessary to execute your explicit requests (such as uploading videos or reading your channel analytics).</p>

    <h2>4. Meta (Facebook, Instagram &amp; WhatsApp) Data</h2>
    <p>Data received via Meta Graph APIs and Webhooks (including Page comments, Messenger messages, Reels insights, and WhatsApp leads) is stored locally on our secured server at {DOMAIN} solely to deliver the automation features you enable. We never sell or redistribute Meta user data.</p>

    <h2>5. Data Storage, Security &amp; Retention</h2>
    <p>Credentials, OAuth tokens, and operational databases are stored privately on the application server with strict file permissions, HTTPS/TLS encryption in transit, and administrator authentication. Data is retained only while your integration remains active or until you delete it.</p>

    <h2>6. Revoking Access &amp; Data Deletion</h2>
    <p>You may revoke {APP_NAME}&rsquo;s access at any time from your <a href="https://myaccount.google.com/permissions" target="_blank" rel="noopener">Google Account Permissions</a> or <a href="https://www.facebook.com/settings?tab=business_tools" target="_blank" rel="noopener">Facebook Business Integrations</a> settings. To request complete deletion of stored tokens and logs, see our <a href="{DOMAIN}/data-deletion">Data Deletion page</a> or email <a href="mailto:{CONTACT_EMAIL}">{CONTACT_EMAIL}</a>.</p>

    <h2>7. Contact Us</h2>
    <p>If you have questions about this Privacy Policy, contact {ORG_NAME} at <a href="mailto:{CONTACT_EMAIL}">{CONTACT_EMAIL}</a>.</p>
    """
    return _page_shell("Privacy Policy", body)


def render_terms_and_conditions() -> str:
    body = f"""
    <h1>Terms and Conditions</h1>
    <div class="muted">Last updated: {LAST_UPDATED} &middot; Domain: <a href="{DOMAIN}">{DOMAIN}</a></div>

    <p>By accessing or using {APP_NAME} at <a href="{DOMAIN}">{DOMAIN}</a>, you agree to be bound by these Terms and Conditions (&ldquo;Terms&rdquo;). If you do not agree, do not use the service.</p>

    <h2>1. Description of Service</h2>
    <p>{APP_NAME} is an AI-powered video production, publishing, analytics, community management, and voice assistant platform operated by {ORG_NAME}.</p>

    <h2>2. Authorized Use &amp; Third-Party Platform Compliance</h2>
    <ul>
      <li>You represent that you own or have explicit permission to manage every YouTube channel, Facebook Page, Instagram account, TikTok account, and WhatsApp Business number you connect.</li>
      <li>Your use of YouTube integrations is also bound by the <a href="https://www.youtube.com/t/terms" target="_blank" rel="noopener">YouTube Terms of Service</a> and <a href="https://policies.google.com/privacy" target="_blank" rel="noopener">Google Privacy Policy</a>.</li>
      <li>Your use of Facebook, Instagram, and WhatsApp integrations is bound by Meta&rsquo;s Platform Terms and Developer Policies.</li>
      <li>You agree not to use {APP_NAME} to publish unlawful, infringing, deceptive, spam, or abusive content.</li>
    </ul>

    <h2>3. User Content &amp; Responsibility</h2>
    <p>You retain full ownership of all scripts, audio, video files, and assets you create or upload. You are solely responsible for reviewing AI-generated drafts, captions, and automated replies before or after publication.</p>

    <h2>4. Account Security</h2>
    <p>You are responsible for safeguarding your administrator credentials and API keys configured inside {APP_NAME}. Notify us immediately at <a href="mailto:{CONTACT_EMAIL}">{CONTACT_EMAIL}</a> if you suspect unauthorized access.</p>

    <h2>5. Availability &amp; Disclaimer</h2>
    <p>{APP_NAME} is provided &ldquo;as is&rdquo; and &ldquo;as available&rdquo;. Because the platform relies on third-party APIs (Google/YouTube, Meta, stock media providers, and AI services), {ORG_NAME} is not liable for downtime, quota limits, or policy changes imposed by external platforms.</p>

    <h2>6. Termination</h2>
    <p>You may stop using the service and revoke all connected API tokens at any time. We reserve the right to suspend access in the event of abuse or violation of these Terms.</p>

    <h2>7. Changes to Terms</h2>
    <p>We may update these Terms periodically. Continued use of <a href="{DOMAIN}">{DOMAIN}</a> after updates constitutes acceptance of the revised Terms.</p>

    <h2>8. Contact</h2>
    <p>For questions regarding these Terms, contact {ORG_NAME} at <a href="mailto:{CONTACT_EMAIL}">{CONTACT_EMAIL}</a>.</p>
    """
    return _page_shell("Terms and Conditions", body)


def render_data_deletion() -> str:
    body = f"""
    <h1>User Data Deletion Instructions</h1>
    <div class="muted">Last updated: {LAST_UPDATED} &middot; Domain: <a href="{DOMAIN}">{DOMAIN}</a></div>

    <p>{APP_NAME} ({ORG_NAME}) respects your control over your data. Follow any of the options below to remove your connected account data:</p>
    <ol>
      <li><strong>Disconnect inside {APP_NAME}:</strong> Open <a href="{DOMAIN}">{DOMAIN}</a> &rarr; <strong>Settings</strong> and clear or revoke your YouTube OAuth token, Facebook Page token, or other API credentials.</li>
      <li><strong>Revoke via Google / Meta:</strong>
        <ul>
          <li>Google/YouTube: Visit <a href="https://myaccount.google.com/permissions" target="_blank" rel="noopener">Google Account Permissions</a> and remove <strong>{APP_NAME}</strong>.</li>
          <li>Facebook/Instagram: Visit <a href="https://www.facebook.com/settings?tab=business_tools" target="_blank" rel="noopener">Facebook Business Integrations</a> and remove the app.</li>
        </ul>
      </li>
      <li><strong>Request Full Server Deletion:</strong> Email <a href="mailto:{CONTACT_EMAIL}">{CONTACT_EMAIL}</a> with subject <code>Data Deletion Request — {APP_NAME}</code> and your account/Page ID. All associated tokens, logs, and stored records will be permanently deleted within 7 business days.</li>
    </ol>
    """
    return _page_shell("Data Deletion Instructions", body)
