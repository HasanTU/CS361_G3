"""Load test for the e-Mailbox API: staff flow, 80% reads / 20% writes.

    locust -f aws_deploy/locustfile.py --host https://<api-id>.execute-api.us-east-1.amazonaws.com

Each simulated user logs in as a staff test account, then repeats:
    40%  GET   /api/v1/documents       list all documents   (read)
    40%  GET   /api/v1/documents/<id>  open one document    (read)
    20%  PATCH /api/v1/documents/<id>  edit sender + date   (write, [LOADTEST] docs only)

No uploads, no deletes. Remove test data afterwards with:
    uv run aws_deploy/loadtest_data.py cleanup
"""

import random
from datetime import date, timedelta

from locust import HttpUser, between, task

PASSWORD = "LoadTest123!"  # test-only password from loadtest_data.py
STAFF_ACCOUNTS = ["loadtest01@example.com", "loadtest02@example.com"]
SENDERS = ["สำนักงานเลขานุการคณะ", "ฝ่ายวิชาการ", "งานทะเบียนและประเมินผล", "งานการเงินและพัสดุ"]


class StaffUser(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        """Log in once and load the document list."""
        response = self.client.post(
            "/api/v1/auth/login",
            json={"email": random.choice(STAFF_ACCOUNTS), "password": PASSWORD},
            name="POST /auth/login",
        )
        token = response.json().get("token") if response.ok else None
        self.client.headers["Authorization"] = f"Bearer {token}"
        self.doc_ids = []
        self.test_doc_ids = []
        self.list_documents()

    @task(4)
    def list_documents(self):
        response = self.client.get("/api/v1/documents", name="GET /documents (list)")
        if response.ok:
            documents = response.json().get("documents", [])
            self.doc_ids = [d["id"] for d in documents]
            self.test_doc_ids = [d["id"] for d in documents if d["title"].startswith("[LOADTEST]")]

    @task(4)
    def view_document(self):
        if self.doc_ids:
            doc_id = random.choice(self.doc_ids)
            self.client.get(f"/api/v1/documents/{doc_id}", name="GET /documents/[id] (detail)")

    @task(2)
    def edit_document(self):
        if self.test_doc_ids:
            doc_id = random.choice(self.test_doc_ids)
            new_date = date.today() - timedelta(days=random.randint(0, 30))
            self.client.patch(
                f"/api/v1/documents/{doc_id}",
                json={"sender": random.choice(SENDERS), "document_date": new_date.isoformat()},
                name="PATCH /documents/[id] (write)",
            )
