import imaplib
import os

import requests


class TrackerClient:
    def __init__(self):
        self.session = requests.Session()
        self.base = "https://tracker.example.com"

    def create(self, title):
        return self.session.post(f"{self.base}/issues", json={"title": title}).status_code


def open_mailbox():
    box = imaplib.IMAP4_SSL("imap.example.com")
    box.login(os.environ["MAIL_USER"], os.environ["MAIL_PASS"])
    return box
