import json
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage
import requests
import os
import time
from database import get_setting

# Store last notification time to prevent spamming
# Format: {channel: timestamp}
last_notification = {}
NOTIFICATION_COOLDOWN = 60 # seconds
TELEGRAM_TIMEOUT = (5, 15) # (connect timeout, read timeout) in seconds
SMTP_TIMEOUT = 15 # seconds

def send_email(subject, body, snapshot_path=None):
    """Send an email using SMTP settings from database."""
    try:
        smtp_server = get_setting("smtp_server")
        smtp_port = get_setting("smtp_port")
        smtp_user = get_setting("smtp_user")
        smtp_password = get_setting("smtp_password")
        receiver_email = get_setting("receiver_email")
        
        if not all([smtp_server, smtp_port, smtp_user, smtp_password, receiver_email]):
            print("Email notification skipped: Missing SMTP settings.")
            return False

        msg = MIMEMultipart()
        msg["Subject"] = subject
        msg["From"] = smtp_user
        msg["To"] = receiver_email
        
        msg.attach(MIMEText(body, "plain"))
        
        if snapshot_path and os.path.exists(snapshot_path):
            with open(snapshot_path, "rb") as f:
                img_data = f.read()
                image = MIMEImage(img_data, name=os.path.basename(snapshot_path))
                msg.attach(image)
        
        with smtplib.SMTP(smtp_server, int(smtp_port), timeout=SMTP_TIMEOUT) as server:
            server.starttls()
            server.login(smtp_user, smtp_password)
            server.send_message(msg)
            
        print(f"Email sent to {receiver_email}")
        return True
    except Exception as e:
        print(f"Failed to send email: {e}")
        return False

def send_telegram(message, snapshot_path=None, event_id=None):
    """Send a Telegram message (with Confirm / False alarm buttons) using Bot API."""
    try:
        bot_token = get_setting("telegram_bot_token")
        chat_id = get_setting("telegram_chat_id")
        
        if not all([bot_token, chat_id]):
            print("Telegram notification skipped: Missing Bot settings.")
            return False

        reply_markup = None
        if event_id is not None:
            reply_markup = json.dumps({
                "inline_keyboard": [[
                    {"text": "Confirm", "callback_data": f"confirm:{event_id}"},
                    {"text": "False alarm", "callback_data": f"false_alarm:{event_id}"},
                ]]
            })

        # Send Photo if available
        if snapshot_path and os.path.exists(snapshot_path):
            url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
            with open(snapshot_path, "rb") as f:
                files = {"photo": f}
                data = {"chat_id": chat_id, "caption": message}
                if reply_markup:
                    data["reply_markup"] = reply_markup
                response = requests.post(url, data=data, files=files, timeout=TELEGRAM_TIMEOUT)
        else:
            # Send Text only
            url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            data = {"chat_id": chat_id, "text": message}
            if reply_markup:
                data["reply_markup"] = reply_markup
            response = requests.post(url, data=data, timeout=TELEGRAM_TIMEOUT)
            
        if response.status_code == 200:
            print(f"Telegram message sent to {chat_id}")
            return True
        else:
            print(f"Telegram failed: {response.text}")
            return False

    except requests.exceptions.Timeout:
        print(
            "Failed to send telegram: Connection to api.telegram.org timed out. "
            "Your network/ISP may be blocking or throttling Telegram HTTPS traffic. "
            "Try enabling a VPN, setting HTTPS_PROXY, or using Email notifications instead."
        )
        return False
    except Exception as e:
        print(f"Failed to send telegram: {e}")
        return False

def trigger_notifications(
    event_type,
    confidence,
    snapshot_path=None,
    *,
    alert_level=None,
    zone=None,
    reason=None,
    rules_fired=None,
    event_id=None,
):
    """Trigger enabled notifications with KRR explanation (skips Normal events)."""
    global last_notification
    level = (alert_level or "").lower()
    if level == "normal":
        return

    current_time = time.time()
    
    # Global cooldown to avoid spamming for same event burst (except Critical)
    if level != "critical" and current_time - last_notification.get("global", 0) < NOTIFICATION_COOLDOWN:
        print("Notification skipped due to cooldown.")
        return

    level_label = (level or event_type).upper()
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
    zone_label = zone or "unknown"
    reason_label = reason or f"Detected {event_type} ({confidence * 100:.1f}% confidence)"
    rules_label = ", ".join(rules_fired) if rules_fired else "N/A"

    subject = f"{level_label}: Fire Guard AI Alert"
    body = (
        f"{level_label} {timestamp}\n"
        f"Zone: {zone_label}\n"
        f"Reason: {reason_label}\n"
        f"Rules: {rules_label}\n"
        f"Confidence: {confidence * 100:.1f}%\n"
        f"Check the dashboard to reply Confirm or False alarm."
    )
    
    email_enabled = get_setting("email_enabled") == "true"
    telegram_enabled = get_setting("telegram_enabled") == "true"
    
    if email_enabled:
        send_email(subject, body, snapshot_path)
        
    if telegram_enabled:
        send_telegram(body, snapshot_path, event_id=event_id)
        
    last_notification["global"] = current_time
