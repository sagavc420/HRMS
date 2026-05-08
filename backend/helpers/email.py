from datetime import datetime, timezone
from typing import Optional
import logging
import asyncio
import resend

from database import db
from config import RESEND_API_KEY, SENDER_EMAIL
from models import EmailNotification

logger = logging.getLogger(__name__)

if RESEND_API_KEY:
    resend.api_key = RESEND_API_KEY

# ==================== EMAIL NOTIFICATION HELPERS ====================

async def send_email_notification(
    recipient_email: str,
    recipient_name: str,
    subject: str,
    html_content: str,
    notification_type: str,
    related_id: Optional[str] = None
):
    """Send email notification using Resend"""
    notification = EmailNotification(
        recipient_email=recipient_email,
        recipient_name=recipient_name,
        subject=subject,
        notification_type=notification_type,
        related_id=related_id
    )
    
    if not RESEND_API_KEY:
        logger.warning("RESEND_API_KEY not configured, skipping email notification")
        notification.status = "skipped"
        notification.error_message = "Email service not configured"
        notif_dict = notification.model_dump()
        notif_dict["created_at"] = notif_dict["created_at"].isoformat()
        await db.email_notifications.insert_one(notif_dict)
        return notification
    
    try:
        params = {
            "from": SENDER_EMAIL,
            "to": [recipient_email],
            "subject": subject,
            "html": html_content
        }
        
        # Run sync SDK in thread to keep FastAPI non-blocking
        email = await asyncio.to_thread(resend.Emails.send, params)
        
        notification.status = "sent"
        notification.sent_at = datetime.now(timezone.utc)
        logger.info(f"Email sent to {recipient_email}: {subject}")
        
    except Exception as e:
        notification.status = "failed"
        notification.error_message = str(e)
        logger.error(f"Failed to send email to {recipient_email}: {str(e)}")
    
    notif_dict = notification.model_dump()
    notif_dict["created_at"] = notif_dict["created_at"].isoformat()
    if notif_dict.get("sent_at"):
        notif_dict["sent_at"] = notif_dict["sent_at"].isoformat()
    await db.email_notifications.insert_one(notif_dict)
    
    return notification

def get_leave_email_html(employee_name: str, leave_type: str, start_date: str, end_date: str, days: int, status: str, action_by: str = None):
    """Generate HTML email for leave notifications"""
    status_color = "#16A34A" if status == "approved" else "#DC2626" if status == "rejected" else "#CA8A04"
    status_text = status.upper().replace("_", " ")
    
    return f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
        <div style="background-color: #DC2626; padding: 20px; text-align: center;">
            <h1 style="color: white; margin: 0;">SGI HRMS</h1>
            <p style="color: #FCA5A5; margin: 5px 0 0 0;">Leave Notification</p>
        </div>
        <div style="background-color: #f9fafb; padding: 30px;">
            <h2 style="color: #1f2937; margin-top: 0;">Leave Request {status_text}</h2>
            <p style="color: #4b5563;">Dear {employee_name},</p>
            <p style="color: #4b5563;">Your leave request has been updated:</p>
            <table style="width: 100%; border-collapse: collapse; margin: 20px 0;">
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #e5e7eb; color: #6b7280;">Leave Type:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #e5e7eb; font-weight: bold;">{leave_type}</td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #e5e7eb; color: #6b7280;">Duration:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #e5e7eb;">{start_date} to {end_date}</td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #e5e7eb; color: #6b7280;">Days:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #e5e7eb;">{days} day(s)</td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #e5e7eb; color: #6b7280;">Status:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #e5e7eb;">
                        <span style="background-color: {status_color}; color: white; padding: 4px 12px; border-radius: 4px; font-size: 12px;">{status_text}</span>
                    </td>
                </tr>
                {f'<tr><td style="padding: 10px; color: #6b7280;">Processed by:</td><td style="padding: 10px;">{action_by}</td></tr>' if action_by else ''}
            </table>
            <p style="color: #6b7280; font-size: 12px;">This is an automated notification from SGI HRMS.</p>
        </div>
        <div style="background-color: #1f2937; padding: 15px; text-align: center;">
            <p style="color: #9ca3af; margin: 0; font-size: 12px;">© 2026 Sanjay Ghodawat Institute. All rights reserved.</p>
        </div>
    </div>
    """

def get_approval_pending_email_html(approver_name: str, employee_name: str, leave_type: str, start_date: str, end_date: str, days: int, reason: str, approval_level: str):
    """Generate HTML email for pending approval notifications"""
    return f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
        <div style="background-color: #DC2626; padding: 20px; text-align: center;">
            <h1 style="color: white; margin: 0;">SGI HRMS</h1>
            <p style="color: #FCA5A5; margin: 5px 0 0 0;">Action Required</p>
        </div>
        <div style="background-color: #f9fafb; padding: 30px;">
            <h2 style="color: #1f2937; margin-top: 0;">Leave Approval Pending</h2>
            <p style="color: #4b5563;">Dear {approver_name},</p>
            <p style="color: #4b5563;">A leave request requires your approval ({approval_level}):</p>
            <div style="background-color: white; border: 1px solid #e5e7eb; border-radius: 8px; padding: 20px; margin: 20px 0;">
                <p style="margin: 0 0 10px 0;"><strong>Employee:</strong> {employee_name}</p>
                <p style="margin: 0 0 10px 0;"><strong>Leave Type:</strong> {leave_type}</p>
                <p style="margin: 0 0 10px 0;"><strong>Duration:</strong> {start_date} to {end_date} ({days} days)</p>
                <p style="margin: 0;"><strong>Reason:</strong> {reason}</p>
            </div>
            <p style="color: #4b5563;">Please login to the HRMS portal to approve or reject this request.</p>
            <p style="color: #6b7280; font-size: 12px; margin-top: 20px;">This is an automated notification from SGI HRMS.</p>
        </div>
        <div style="background-color: #1f2937; padding: 15px; text-align: center;">
            <p style="color: #9ca3af; margin: 0; font-size: 12px;">© 2026 Sanjay Ghodawat Institute. All rights reserved.</p>
        </div>
    </div>
    """

