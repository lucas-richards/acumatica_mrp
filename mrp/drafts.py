"""Save a draft email (with a PDF attached) into the planner's Fastmail mailbox over IMAP.

Nothing is sent: the message lands in the Drafts folder, where it can be reviewed and sent from Fastmail.
Uses the same login as the outgoing mail settings."""
import html as html_lib
import imaplib
import logging
import time
from email.message import EmailMessage

import requests
from django.conf import settings

log = logging.getLogger(__name__)


class DraftError(Exception):
    """The draft could not be saved; the message is shown to the user."""


GREETING = ['Hi,', 'I hope this email finds you well.', 'Please find our purchasing recommendation attached.',
            'Let me know if you have any questions.']


def fetch_signature():
    """The signature set on the Fastmail identity (the sending address), as (text, html); (None, None) when
    it can't be read. Fastmail adds signatures only in its own compose window, not to drafts saved over IMAP,
    so it is read from the account (JMAP) and added here. The JMAP login is FASTMAIL_API_TOKEN when set,
    otherwise the mailbox login. EMAIL_SIGNATURE (plain text) is the fallback."""
    token = getattr(settings, 'FASTMAIL_API_TOKEN', '')
    kwargs = {'headers': {'Authorization': f'Bearer {token}'}} if token else \
        {'auth': (settings.EMAIL_HOST_USER, settings.EMAIL_HOST_PASSWORD)}
    try:
        session = requests.get(settings.JMAP_SESSION_URL, timeout=10, **kwargs)
        session.raise_for_status()
        session = session.json()
        account = session['primaryAccounts']['urn:ietf:params:jmap:submission']
        reply = requests.post(session['apiUrl'], timeout=10, json={
            'using': ['urn:ietf:params:jmap:core', 'urn:ietf:params:jmap:submission'],
            'methodCalls': [['Identity/get', {'accountId': account}, '0']]}, **kwargs)
        reply.raise_for_status()
        identities = reply.json()['methodResponses'][0][1]['list']
        sender = (settings.DEFAULT_FROM_EMAIL or settings.EMAIL_HOST_USER or '').strip().lower()
        chosen = next((i for i in identities if (i.get('email') or '').lower() == sender), None) or \
            next((i for i in identities if i.get('textSignature') or i.get('htmlSignature')), None)
        if chosen and (chosen.get('textSignature') or chosen.get('htmlSignature')):
            text = (chosen.get('textSignature') or '').strip()
            markup = (chosen.get('htmlSignature') or '').strip()
            return text or None, markup or None
    except (requests.RequestException, KeyError, IndexError, ValueError, TypeError) as error:
        log.warning('Could not read the Fastmail signature: %s', error)
    fallback = (getattr(settings, 'EMAIL_SIGNATURE', '') or '').replace('\\n', '\n').strip()
    return (fallback or None), None


def build_message(*, subject, to, pdf, filename, sender_name='', signature=(None, None)):
    text_signature, html_signature = signature
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = settings.DEFAULT_FROM_EMAIL
    if to:
        message['To'] = to
    body = '\n\n'.join(GREETING) + '\n\n'
    if text_signature or html_signature:
        body += text_signature or ''
    elif sender_name:
        body += 'Thank you,\n' + sender_name
    message.set_content(body.rstrip() + '\n')
    if html_signature:
        paragraphs = ''.join(f'<p>{html_lib.escape(line)}</p>' for line in GREETING)
        message.add_alternative(f'<div>{paragraphs}{html_signature}</div>', subtype='html')
    message.add_attachment(pdf, maintype='application', subtype='pdf', filename=filename)
    return message


def save_draft(*, subject, to, pdf, filename, sender_name='') -> bool:
    """Saves the draft; True when it carries your signature."""
    user, password = settings.EMAIL_HOST_USER, settings.EMAIL_HOST_PASSWORD
    if not user or not password:
        raise DraftError('The mailbox login is not set up (EMAIL_HOST_USER / EMAIL_HOST_PASSWORD).')
    signature = fetch_signature()
    message = build_message(subject=subject, to=to, pdf=pdf, filename=filename, sender_name=sender_name,
                            signature=signature)
    try:
        mailbox = imaplib.IMAP4_SSL(settings.IMAP_HOST, settings.IMAP_PORT, timeout=settings.EMAIL_TIMEOUT)
        try:
            mailbox.login(user, password)
            status, detail = mailbox.append(settings.DRAFTS_FOLDER, '\\Draft', imaplib.Time2Internaldate(time.time()),
                                            message.as_bytes())
            if status != 'OK':
                raise DraftError(f'The mailbox refused the draft: {detail}')
            return bool(signature[0] or signature[1])
        finally:
            try:
                mailbox.logout()
            except Exception:
                pass
    except DraftError:
        raise
    except (imaplib.IMAP4.error, OSError) as error:
        raise DraftError(f'Could not save the draft in the mailbox ({error}). Check the mailbox login and that '
                         f'the app password allows IMAP.') from error
