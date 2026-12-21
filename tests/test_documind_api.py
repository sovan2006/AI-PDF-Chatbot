"""Contract tests for the REST adapter (no Gemini credentials or model download)."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

import documind_api as api

PDF = b"%PDF-1.7\nadapter contract fixture\n"


class AdapterContract(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "research.pdf"
        self.hash = hashlib.sha256(PDF).hexdigest()
        self.rows = []
        self.key = api.document_id(str(self.path))
        collection = SimpleNamespace(get=lambda **_: {"metadatas": self.rows}, count=lambda: len(self.rows))
        vector_store = SimpleNamespace(
            collection=collection,
            delete_by_source=Mock(side_effect=self.delete_source),
        )
        self.documents = SimpleNamespace(upload_directory=self.root,
                                         embedding_manager=SimpleNamespace(model_name="all-MiniLM-L6-v2"),
                                         vector_store=vector_store,
                                         _is_file_indexed=lambda digest: any(row.get("file_hash") == digest for row in self.rows),
                                         process_uploaded_file=Mock(side_effect=self.process))
        self.rag = SimpleNamespace(ask_question=Mock(return_value={"answer": "Finding [Source 1].", "sources": [
            {"rank": 1, "file": "research.pdf", "page": 1, "chunk_index": 0, "hybrid_score": .0164}
        ]}))
        self.enterContext(patch.object(api, "services", SimpleNamespace(documents=self.documents, rag=self.rag)))
        self.client = self.enterContext(TestClient(api.app))

    def process(self, file):
        path = self.root / file.name
        path.write_bytes(file.getvalue())
        self.rows.append({"source": str(path), "file_hash": hashlib.sha256(file.getvalue()).hexdigest(), "total_pages": 1})
        return {"status": "indexed", "filename": file.name, "pages": 1, "chunks": 1, "embeddings": 1}

    def delete_source(self, source):
        matching = [row for row in self.rows if row["source"] == source]
        self.rows[:] = [row for row in self.rows if row["source"] != source]
        return len(matching)

    def upload(self, name="research.pdf", data=PDF):
        return self.client.post("/api/documents/upload", files=[("files", (name, data, "application/pdf"))])

    def test_upload_duplicate_invalid_and_stats(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.json()["status"], "online")
        self.assertRegex(health.headers["x-request-id"], r"^[0-9a-f]{32}$")
        self.assertEqual(self.client.get("/api/auth/verify").json(), {"authenticated": True, "auth_enabled": False})
        self.assertEqual(self.client.get("/api/ready").status_code, 503)
        self.assertEqual(self.client.get("/api/knowledge-base/stats").json()["chunks"], 0)
        batch = self.client.post("/api/documents/upload", files=[
            ("files", ("../research.pdf", PDF, "application/pdf")),
            ("files", ("unreadable.pdf", b"not a pdf", "application/pdf")),
        ]).json()["results"]
        self.assertEqual([r["status"] for r in batch], ["indexed", "failed"])
        self.assertEqual(batch[0]["pages"], 1)
        self.assertEqual(self.upload("copy.pdf").json()["results"][0]["status"], "duplicate")
        self.assertEqual(self.upload(data=PDF + b" different").json()["results"][0]["status"], "failed")
        self.assertEqual(self.documents.process_uploaded_file.call_count, 1)
        self.assertEqual(self.client.get("/api/knowledge-base/stats").json()["documents"], 1)
        row = self.client.get("/api/documents").json()[0]
        self.assertEqual(row["id"], self.key)
        self.assertNotIn("source", row)

    def test_document_access_and_download(self):
        self.upload()
        endpoint = f"/api/documents/{self.key}/file"
        self.assertEqual(self.client.get(endpoint).content, PDF)
        self.assertEqual(self.client.head(endpoint).status_code, 200)
        self.assertIn("attachment", self.client.get(endpoint + "?download=true").headers["content-disposition"])
        self.assertEqual(self.client.get(endpoint, headers={"Range": "bytes=0-3"}).content, b"%PDF")
        self.path.write_bytes(b"wrong bytes")
        self.assertEqual(self.client.get(endpoint).status_code, 404)
        self.assertEqual(self.client.get("/api/documents/not-a-document/file").status_code, 404)

    def test_document_deletion_removes_file_and_indexed_metadata(self):
        self.upload()
        response = self.client.delete(f"/api/documents/{self.key}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["chunks_removed"], 1)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.client.get("/api/documents").json(), [])
        self.assertEqual(self.client.get(f"/api/documents/{self.key}/file").status_code, 404)

    def test_chat_scope_and_citations(self):
        self.assertEqual(self.client.post("/api/chat", json={"question": "What is the finding?"}).status_code, 409)
        self.upload()
        response = self.client.post("/api/chat", json={"question": "What is the finding?", "document_id": self.key})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["sources"][0]["page"], 1)
        self.rag.ask_question.assert_called_once_with(question="What is the finding?", top_k=5, score_threshold=.35,
                                                     source_filter=str(self.path))
        self.assertEqual(self.client.post("/api/chat", json={"question": "What?", "document_id": "unknown"}).status_code, 404)
        self.assertEqual(self.client.post("/api/chat", json={"question": " "}).status_code, 422)
        self.rag.ask_question.side_effect = RuntimeError("internal details")
        failure = self.client.post("/api/chat", json={"question": "What is the finding?"})
        self.assertEqual(failure.status_code, 503)
        self.assertNotIn("internal details", failure.text)

    def test_cors_range_headers_and_batch_limit(self):
        preflight = self.client.options(
            "/api/documents",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Range",
            },
        )
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(preflight.headers.get("access-control-allow-origin"), "http://localhost:5173")

        self.upload()
        response = self.client.get(
            f"/api/documents/{self.key}/file",
            headers={"Origin": "http://localhost:5173", "Range": "bytes=0-3"},
        )
        self.assertEqual(response.status_code, 206)
        exposed = response.headers.get("access-control-expose-headers", "").lower()
        for header in ("accept-ranges", "content-range", "content-length", "content-disposition"):
            self.assertIn(header, exposed)

        too_many = [("files", (f"doc{i}.pdf", PDF, "application/pdf")) for i in range(api.MAX_FILES + 1)]
        self.assertEqual(self.client.post("/api/documents/upload", files=too_many).status_code, 422)


if __name__ == "__main__":
    unittest.main()
