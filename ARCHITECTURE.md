# Code Architecture

ระบบ e-Mailbox แบ่งออกเป็น 2 Backend ที่ทำงานแยกกันบน Infrastructure คนละชุด
แต่ใช้ Frontend เดียวกันและ Database Schema เดียวกัน

| | backend (V1) | backend_v2 |
|---|---|---|
| Runtime | Flask + Docker | AWS Lambda (Python 3.11) |
| Auth | Session cookie + MongoDB password hash | Cognito JWT (RS256, verified) |
| Role check | `user["role"] == "ADMIN"` | `"ADMIN" in cognito:groups` |
| Doc access | `receiver == user["name"]` | `sub in assigned_to` (exact match) |
| File storage | Local `/uploads` volume | Amazon S3 |
| Search | Trie build per request (no cache) | Trie build per request + 30s cache |
| Pagination | ไม่มี (`find_all()` ทั้งหมด) | มี (`page`, `page_size`) |
| Tests | ไม่มี | pytest + Hypothesis (175 tests) |

---

## Table of Contents

- [Overall System Diagram](#overall-system-diagram)
- [Backend V1 — Flask / Docker](#backend-v1--flask--docker)
  - [app.py — Entry Point](#apppy--entry-point)
  - [config.py — Configuration](#configpy--configuration)
  - [routes/auth.py — Auth Routes](#routesauthpy--auth-routes)
  - [routes/documents.py — Document Routes](#routesdocumentspy--document-routes)
  - [routes/search.py — Search Route](#routessearchpy--search-route)
  - [services/document_service.py](#servicesdocument_servicepy)
  - [services/file_storage_service.py](#servicesfile_storage_servicepy)
  - [services/trie_search_service.py](#servicestrie_search_servicepy)
  - [models/document.py](#modelsdocumentpy)
  - [models/user.py](#modelsuserpy)
- [Backend V2 — Lambda / Serverless](#backend-v2--lambda--serverless)
  - [functions/auth — Auth Lambda](#functionsauth--auth-lambda)
  - [functions/documents — Documents Lambda](#functionsdocuments--documents-lambda)
  - [functions/search — Search Lambda](#functionssearch--search-lambda)
  - [shared/auth — Token Verification](#sharedauth--token-verification)
  - [shared/domain — Business Entities](#shareddomain--business-entities)
  - [shared/ports — Interfaces](#sharedports--interfaces)
  - [shared/adapters — Implementations](#sharedadapters--implementations)
- [Frontend](#frontend)
- [Infrastructure](#infrastructure)
- [Data Flow: Document Registration (V2)](#data-flow-document-registration-v2)
- [Data Flow: Document List (V2)](#data-flow-document-list-v2)

---

## Overall System Diagram

```
Browser
  │
  ├── [Local / Dev]  http://localhost:5000
  │       │
  │       └── Docker Compose
  │               ├── Flask App  (backend/)        :5000
  │               └── MongoDB                      :27017
  │
  └── [Production]
          │
          ├── S3 Static Website  (frontend/)
          │       └── HTML + CSS + JS
          │
          └── API Gateway HTTP API v2
                  │
                  ├── ANY /api/v1/auth/{proxy+}      → Lambda: cs361-g3-v2-auth
                  ├── ANY /api/v1/documents/{proxy+} → Lambda: cs361-g3-v2-documents
                  └── ANY /api/v1/search/{proxy+}    → Lambda: cs361-g3-v2-search
                          │
                          ├── MongoDB Atlas  (documents collection)
                          ├── S3 Bucket      (cs361-g3-documents-<account>)
                          └── Cognito User Pool  (identity + groups)
```

---

## Backend V1 — Flask / Docker

ระบบเวอร์ชันแรกที่รันบน Docker ใช้ Flask เป็น Web Framework, MongoDB เป็นฐานข้อมูล
และเก็บไฟล์ไว้ใน Local Volume `/uploads`  
Auth ใช้ Session Cookie + bcrypt hash ที่เก็บใน MongoDB ไม่ผ่าน Cognito

```
backend/
  app.py              ← Entry point, register blueprints, run seeds
  config.py           ← Environment variables
  routes/
    auth.py           ← /api/v1/auth/*
    documents.py      ← /api/v1/documents/*
    search.py         ← /api/v1/search/trie
  services/
    document_service.py       ← Business logic: register, get, update, delete
    file_storage_service.py   ← Local file I/O
    trie_search_service.py    ← In-memory prefix tree
  models/
    database.py       ← MongoDB connection
    document.py       ← CRUD operations on `documents` collection
    user.py           ← Authenticate against `users` collection
    document_type.py  ← CRUD on `document_types` collection
```

---

### [app.py](backend/app.py) — Entry Point

**หน้าที่:** สร้าง Flask application, ผูก Blueprint ทั้งหมดเข้าด้วยกัน, รัน seed data
เมื่อ startup

```
create_app()
  ├── Flask(static_folder="../frontend")  ← serve frontend จาก /frontend/*
  ├── config.from_object(config)
  ├── CORS(r"/api/*")                     ← อนุญาต cross-origin request จาก frontend
  ├── register_blueprint(documents_bp)    ← /api/v1/documents
  ├── register_blueprint(search_bp)       ← /api/v1/search
  ├── register_blueprint(auth_bp)         ← /api/v1/auth
  ├── seed_mvp_documents()                ← เพิ่ม demo documents ถ้า DB ว่าง
  ├── seed_users()     ← เมื่อ SEED_MOCK_USERS=true
  └── seed_documents() ← เมื่อ SEED_MOCK_DOCUMENTS=true
```

---

### [config.py](backend/config.py) — Configuration

**หน้าที่:** อ่าน environment variables ทั้งหมดมาไว้ที่เดียว ทุก module import จากที่นี่

| Variable | Default | ใช้ทำอะไร |
|---|---|---|
| `MONGO_URI` | `mongodb://localhost:27017/e_mailbox` | MongoDB connection string |
| `SECRET_KEY` | `e-mailbox-development-secret` | Sign session cookie |
| `UPLOAD_FOLDER` | `uploads` | โฟลเดอร์เก็บไฟล์ที่ upload |
| `SEED_MOCK_USERS` | `false` | เปิด seed user ตอน startup |
| `SEED_MOCK_DOCUMENTS` | `false` | เปิด seed document ตอน startup |

---

### [routes/auth.py](backend/routes/auth.py) — Auth Routes

**หน้าที่:** จัดการ login/logout และให้รายชื่อ user ที่ Admin เลือกเป็นผู้รับเอกสารได้
Auth ทำงานผ่าน Server-side session (Flask session cookie)

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/auth/login` | ตรวจ email/password กับ MongoDB → set session |
| POST | `/api/v1/auth/logout` | clear session |
| GET | `/api/v1/auth/users` | คืนรายชื่อ user ทั้งหมด (Admin เท่านั้น) |

**Helper functions** ที่ routes อื่น import ไปใช้:
- `get_current_user()` — อ่าน session → query MongoDB → return user dict หรือ None
- `auth_error()` — return 401 JSON
- `admin_error()` — return 403 JSON
- `is_known_user_name(name)` — ตรวจว่าชื่อผู้รับมีใน USERS collection จริง

---

### [routes/documents.py](backend/routes/documents.py) — Document Routes

**หน้าที่:** HTTP layer สำหรับ document CRUD ทั้งหมด ทำหน้าที่ตรวจสิทธิ์เบื้องต้นแล้วส่งต่อให้ `DocumentService`

| Method | Path | Admin | User |
|---|---|---|---|
| POST | `/api/v1/documents` | ✅ upload + register | ❌ 403 |
| GET | `/api/v1/documents` | ✅ เห็นทั้งหมด | ✅ เห็นเฉพาะที่ `receiver == name` |
| GET | `/api/v1/documents/<id>` | ✅ | ✅ เฉพาะของตัวเอง |
| PATCH | `/api/v1/documents/<id>` | ✅ แก้ metadata/file | ❌ 403 |
| DELETE | `/api/v1/documents/<id>` | ✅ | ❌ 403 |
| GET | `/api/v1/documents/<id>/file` | ✅ | ✅ เฉพาะของตัวเอง |

---

### [routes/search.py](backend/routes/search.py) — Search Route

**หน้าที่:** สร้าง Trie จาก documents ที่ user มีสิทธิ์เห็น แล้ว serialize เป็น JSON ส่งให้ client ทำ search ฝั่ง browser

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/search/trie` | Build trie จาก `title + sender + receiver` → return JSON |

Trie สร้างใหม่ทุก request ไม่มี cache (ต่างจาก V2)

---

### [services/document_service.py](backend/services/document_service.py)

**หน้าที่:** Business logic ของ document ทั้งหมด เป็น layer กลางระหว่าง HTTP route กับ Database/Storage ป้องกัน orphaned file ด้วย rollback เมื่อ DB ล้มเหลว

```
DocumentService
  ├── register_document(...)
  │     ├── FileStorageService.save_file()    → เก็บไฟล์ก่อนเสมอ
  │     ├── Document(...).create()            → insert MongoDB
  │     └── [rollback] delete_file() หาก create() ล้มเหลว
  │
  ├── get_document(id)         → Document.find_by_id()
  ├── get_all_documents()      → Document.find_all()  (ไม่มี pagination)
  │
  ├── update_document(id, changes, file?)
  │     ├── save_file() ถ้ามีไฟล์ใหม่
  │     ├── document.update(**changes)
  │     └── delete_file(old) เมื่อ update สำเร็จ
  │
  ├── delete_document(id)
  │     ├── document.delete()    → remove MongoDB record
  │     └── delete_file()        → remove local file
  │
  └── get_document_file(id)    → FileStorageService.get_file()
```

---

### [services/file_storage_service.py](backend/services/file_storage_service.py)

**หน้าที่:** จัดการไฟล์บน Local Filesystem สำหรับ V1 ป้องกัน Path Traversal Attack และป้องกัน filename collision

```
FileStorageService(upload_folder=UPLOAD_FOLDER)
  │
  ├── save_file(uploaded_file)
  │     ├── secure_filename()         → strip directory traversal, null bytes
  │     ├── uuid4().hex + "_" + name  → unique filename, ป้องกัน collision
  │     └── return {file_path, file_name, file_type, file_size}
  │
  ├── get_file(file_path)
  │     ├── resolve absolute path
  │     ├── ตรวจว่าอยู่ใน upload_folder (ป้องกัน traversal)
  │     └── raise FileNotFoundError ถ้าไม่มีไฟล์
  │
  └── delete_file(file_path)   → unlink, return True/False
```

---

### [services/trie_search_service.py](backend/services/trie_search_service.py)

**หน้าที่:** สร้าง in-memory Prefix Tree สำหรับ real-time search ฝั่ง client  
index suffix ทุกตำแหน่งของแต่ละ word เพื่อรองรับภาษาไทยที่ไม่มี space คั่น

```
TrieSearchService
  ├── insert(text, doc_id)
  │     └── index ทุก suffix ของทุก word ใน text
  │         (เช่น "สาขา" → index "สาขา", "าขา", "ขา", "า")
  │
  ├── search(prefix)   → BFS collect doc_ids จาก prefix node ลงมา
  ├── to_dict()        → serialize เป็น nested dict สำหรับ JSON
  └── build_from_documents(docs)
        └── insert(title), insert(sender), insert(receiver) ทุก doc
```

---

### [models/document.py](backend/models/document.py)

**หน้าที่:** Python class ที่แมปกับ `documents` collection ใน MongoDB  
ทำ validate ทุก field ใน `__init__` ก่อน insert เสมอ

```
Document  (collection: "documents")
  Fields: id, title, document_date, sender, receiver,
          file_path, file_name, file_type, file_size,
          uploaded_by, uploaded_at, document_type_id

  ├── __init__(**fields)    → validate ทุก field, raise ValueError ถ้าผิด
  ├── create()              → insert_one() → self.id = inserted_id
  ├── find_by_id(id)        → find_one({"_id": ObjectId(id)})
  ├── find_all()            → find() ทั้งหมด ไม่มี filter ไม่มี pagination
  ├── update(**changes)
  │     ├── build candidate Document ใหม่เพื่อ validate ก่อน save
  │     └── update_one({"_id": id}, {"$set": ...})
  ├── delete()              → delete_one() → return bool
  └── from_mongo(bson_dict) → class method สร้าง instance จาก raw MongoDB result
```

---

### [models/user.py](backend/models/user.py)

**หน้าที่:** ดึงข้อมูล user และตรวจสอบ password จาก `users` collection

```
User  (collection: "users")
  ├── find_by_email(email)
  │     └── find_one({"email": email.lower()})
  │
  └── authenticate(email, password)
        ├── find_by_email()
        ├── check_password_hash(user["password_hash"], password)
        └── return {id, email, name, role, faculty}  หรือ None
```

---

## Backend V2 — Lambda / Serverless

ออกแบบตาม **Clean Architecture + Ports & Adapters**  
Domain logic ไม่มี dependency ต่อ AWS SDK, Flask, หรือ MongoDB ใดๆ ทดสอบได้ 100% offline

```
backend_v2/
  functions/
    auth/           → Lambda: cs361-g3-v2-auth      (login, logout, users, me)
    documents/      → Lambda: cs361-g3-v2-documents  (CRUD + workflow)
    search/         → Lambda: cs361-g3-v2-search     (trie index)
  shared/
    auth/           → token verification, Caller model, request auth
    domain/         → pure business entities (ไม่ import อะไรนอก stdlib)
    ports/          → abstract interfaces (ABC)
    adapters/       → concrete implementations (MongoDB, S3, Cognito)
```

**Pattern ที่แต่ละ Lambda ใช้เหมือนกัน:**
```
handler.py
  ├── get_use_cases()         → lazy init adapters ครั้งแรก, reuse บน warm container
  ├── set_use_cases(uc)       → inject mock สำหรับ offline test
  └── lambda_handler(event)
        ├── OPTIONS            → 204 ก่อน auth ทุกกรณี (CORS preflight)
        ├── authenticate(event)→ verify JWT → Caller
        ├── route dispatch     → regex match rawPath
        └── exception mapping:
              AuthenticationError     → 401
              AuthServiceUnavailable  → 503
              PermissionError         → 403
              LookupError             → 404
              ValueError              → 400
              Exception               → 500 (log server-side, ไม่ leak detail ออก)
```

---

### [functions/auth](backend_v2/functions/auth/) — Auth Lambda

**หน้าที่:** จัดการ identity ของผู้ใช้ผ่าน Cognito เท่านั้น ไม่มี fallback ไป MongoDB ถ้า Cognito ไม่ตอบ → ตอบ 503 ทันที

#### [handler.py](backend_v2/functions/auth/handler.py)

| Method | Path | Auth required | Description |
|---|---|---|---|
| POST | `/api/v1/auth/login` | ❌ | ส่ง credentials ไป Cognito → คืน JWT + set cookie |
| POST | `/api/v1/auth/logout` | ❌ | clear cookie (Max-Age=0) |
| GET | `/api/v1/auth/users` | ✅ Admin | รายชื่อ user จาก Cognito directory |
| GET | `/api/v1/auth/me` | ✅ Any | คืน verified claims จาก token |

Cookie format: `auth_token=<JWT>; Path=/; HttpOnly; Secure; SameSite=None; Max-Age=86400`

#### [use_cases.py](backend_v2/functions/auth/use_cases.py)

**หน้าที่:** Orchestrate การ login กับ Cognito และดึง user list จาก directory

```
AuthUseCases
  ├── login(email, password)
  │     ├── cognito.initiate_auth(USER_PASSWORD_AUTH)
  │     ├── ClientError(NotAuthorizedException, ...)  → PermissionError → 401
  │     ├── ClientError(อื่นๆ) / BotoCoreError         → AuthServiceUnavailableError → 503
  │     ├── verify(id_token)   ← token ที่ได้จาก Cognito ต้องผ่าน verify ก่อนเสมอ
  │     └── return (user_dict, id_token)
  │
  └── list_users()
        └── UserDirectoryPort.list_users()
              → [{"id": sub, "name": name}, ...]
```

---

### [functions/documents](backend_v2/functions/documents/) — Documents Lambda

**หน้าที่:** จัดการ lifecycle ของเอกสารทั้งหมด ตั้งแต่ upload ไปจนถึง delete พร้อม workflow state machine

#### [handler.py](backend_v2/functions/documents/handler.py)

| Method | Path | Admin | Assigned User |
|---|---|---|---|
| GET | `/api/v1/documents` | ✅ เห็นทั้งหมด (paginated) | ✅ เห็นเฉพาะ assigned |
| POST | `/api/v1/documents` | ✅ register + upload | ❌ 403 |
| GET | `/api/v1/documents/<id>` | ✅ | ✅ เฉพาะ assigned |
| GET | `/api/v1/documents/<id>/file` | ✅ | ✅ เฉพาะ assigned |
| PATCH | `/api/v1/documents/<id>` | ✅ edit metadata/file | ❌ 403 |
| PATCH | `/api/v1/documents/<id>/status` | ✅ | ✅ เฉพาะ assigned (ตาม state machine) |
| POST | `/api/v1/documents/<id>/assign` | ✅ | ✅ เฉพาะ assigned (forward) |
| DELETE | `/api/v1/documents/<id>` | ✅ | ❌ 403 |

#### [use_cases.py](backend_v2/functions/documents/use_cases.py)

**หน้าที่:** Orchestrate business operations ทั้งหมด ไม่ยุ่งกับ HTTP หรือ AWS SDK โดยตรง

```
DocumentUseCases
  ├── register_document(title, date, sender, receiver, file_bytes, ...)
  │     ├── resolve_recipient(receiver, users)  → หา sub จาก name/email/sub
  │     ├── storage.save_file()                 → S3
  │     ├── Document(assigned_to=[sub], status=ASSIGNED)
  │     ├── repo.create(document)               → MongoDB
  │     └── [rollback] storage.delete_file() ถ้า repo.create() ล้มเหลว
  │
  ├── list_documents(caller_sub, is_admin, page, page_size)
  │     ├── Admin  → repo.find_all(page, page_size)
  │     └── User   → repo.find_by_assigned_user(sub, page, page_size)
  │
  ├── get_document_details(id, caller_sub, is_admin)
  │     ├── repo.get_by_id(id)
  │     └── document.is_accessible_by(sub, is_admin)  → PermissionError ถ้าไม่มีสิทธิ์
  │
  ├── assign_document(id, recipients, caller_sub, actor, is_admin)
  │     ├── ตรวจสิทธิ์: is_admin OR is_accessible_by(sub)
  │     ├── resolve_recipients(recipients, users)  → list[sub]
  │     └── document.assign_recipients() → transition ASSIGNED/FORWARDED
  │
  ├── update_document_status(id, new_status, caller_sub, actor)
  │     ├── ตรวจสิทธิ์: is_accessible_by(sub)
  │     └── document.transition_status(target) → ตาม ALLOWED_STATUS_TRANSITIONS
  │
  ├── get_document_file(id, caller_sub, is_admin)
  │     └── get_document_details() → storage.get_file()
  │
  ├── edit_document(id, caller_sub, is_admin, title?, date?, sender?, ...)
  │     ├── Admin only
  │     ├── update fields → append StatusLogEntry
  │     └── storage.save_file() + delete old ถ้า replace file
  │
  └── delete_document(id, caller_sub, is_admin)
        ├── Admin only
        ├── storage.delete_file()
        └── repo.delete(id)
```

---

### [functions/search](backend_v2/functions/search/) — Search Lambda

**หน้าที่:** สร้าง Trie index จาก documents ที่ user มีสิทธิ์เห็น และ cache ไว้ 30 วินาที เพื่อลด MongoDB round-trip

#### [handler.py](backend_v2/functions/search/handler.py)

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/search/trie` | คืน trie JSON + count |

#### [use_cases.py](backend_v2/functions/search/use_cases.py)

**หน้าที่:** สร้างและ cache Trie index แยกตาม caller (user ไม่เห็น trie ของคนอื่น)

```
SearchUseCases
  ├── _trie_cache: {(sub, is_admin) → (trie_dict, count, cached_at)}
  │     TTL = 30 วินาที (per warm Lambda container)
  │
  └── get_search_trie(caller_sub, is_admin)
        ├── ตรวจ cache → return ถ้ายังไม่หมดอายุ
        ├── Admin  → repo.find_all()
        ├── User   → repo.find_by_assigned_user(sub)
        ├── TrieSearchIndex.build_from_documents(docs)
        │     └── insert title + sender + receiver ทุก doc
        └── update cache → return (trie_dict, count)

TrieSearchIndex
  ├── insert(text, doc_id)
  │     └── index ทุก suffix ของทุก word (รองรับ Thai ไม่มี space)
  ├── search(prefix)   → BFS return set[doc_id]
  └── to_dict()        → serialize เป็น nested dict
```

---

### [shared/auth](backend_v2/shared/auth/) — Token Verification

**หน้าที่:** ชุด module กลางที่ Lambda ทั้ง 3 ใช้ร่วมกัน ทำหน้าที่ verify JWT และสร้าง `Caller` object

#### [token_verifier.py](backend_v2/shared/auth/token_verifier.py)

**หน้าที่:** ตรวจสอบ Cognito ID Token ทุกขั้นตอน ปฏิเสธทุกอย่างที่ไม่ใช่ verified RS256 token

```
CognitoTokenVerifier
  ├── from_env()     → อ่าน COGNITO_USER_POOL_ID + COGNITO_CLIENT_ID
  └── verify(token)
        1. token ต้องเป็น non-empty string
        2. header: alg == "RS256" AND kid มีค่า  → ปฏิเสธ alg:none ก่อน network
        3. get_signing_key_from_jwt()  → PyJWKClient fetch JWKS (cached 1 ชม.)
           └── PyJWKClientConnectionError → AuthServiceUnavailableError (503)
        4. jwt.decode(RS256, issuer=pool_url, audience=client_id)
           ตรวจ: iss, aud, exp, token_use=="id"
        5. return verified claims dict
        └── ทุก error อื่น → AuthenticationError (401), ไม่ leak detail
```

#### [caller.py](backend_v2/shared/auth/caller.py)

**หน้าที่:** แปลง verified claims เป็น `Caller` object ที่ใช้งานง่าย  
ตัดสิน role จาก `cognito:groups` เท่านั้น ไม่อ่าน `custom:role`, `role`, หรือ `name`

```
Caller (frozen dataclass)
  Fields: sub, email, name, groups, faculty
          claims (hidden จาก repr เพื่อป้องกัน log leak)
  ├── is_admin    → "ADMIN" in groups  (case-sensitive)
  ├── role        → "admin" | "user"
  └── actor_label → email ถ้ามี, ไม่งั้นใช้ sub  (สำหรับ audit trail)

caller_from_claims(claims)
  → อ่าน sub, cognito:groups, email, name, custom:faculty
  → raise AuthenticationError ถ้า sub ว่าง
```

#### [request_auth.py](backend_v2/shared/auth/request_auth.py)

**หน้าที่:** ดึง token จาก API Gateway event (3 ที่) แล้วส่งให้ verifier

```
extract_token(event)
  ├── 1. Authorization: Bearer <token>
  ├── 2. event["cookies"] list → "auth_token=<token>"
  └── 3. Cookie header → "auth_token=<token>"

authenticate(event) → Caller
  ├── extract_token(event)   → None → AuthenticationError (401)
  └── verifier.verify(token) → caller_from_claims(claims)
```

---

### [shared/domain](backend_v2/shared/domain/) — Business Entities

**หน้าที่:** Pure business logic ที่ไม่มี dependency ต่อ framework ใดๆ เปลี่ยน infrastructure ได้โดยไม่ต้องแตะที่นี่

#### [document.py](backend_v2/shared/domain/document.py)

**หน้าที่:** Domain entity หลักของระบบ เก็บ state และ enforce workflow rules

```
Document
  Fields: id, title, document_date, sender, receiver,
          file_path, file_name, file_type, file_size,
          uploaded_by, uploaded_at, status, assigned_to[], status_history[]

  ├── can_transition_to(target)
  │     └── ตรวจ ALLOWED_STATUS_TRANSITIONS[current_status]
  │
  ├── transition_status(new_status, changed_by, note)
  │     ├── can_transition_to() → ValueError ถ้าผิด workflow
  │     └── append StatusLogEntry → audit trail
  │
  ├── assign_recipients(user_ids[], assigned_by, note)
  │     ├── replace assigned_to[]
  │     └── transition_status(ASSIGNED หรือ FORWARDED)
  │
  └── is_accessible_by(user_sub, is_admin=False)
        ├── is_admin → True เสมอ
        ├── user_sub ต้องเป็น string non-empty
        └── return user_sub.strip() in assigned_to  (exact match, case-sensitive)
```

#### [document_status.py](backend_v2/shared/domain/document_status.py)

**หน้าที่:** กำหนด workflow states และ transition rules ของเอกสาร

```
DocumentStatus (Enum):
  RECEIVED → ASSIGNED → FORWARDED → ACKNOWLEDGED → IN_PROGRESS → COMPLETED

ALLOWED_STATUS_TRANSITIONS = {
  RECEIVED:     {ASSIGNED},
  ASSIGNED:     {FORWARDED, ACKNOWLEDGED},
  FORWARDED:    {ACKNOWLEDGED},
  ACKNOWLEDGED: {IN_PROGRESS},
  IN_PROGRESS:  {COMPLETED},
  COMPLETED:    {}
}
```

#### [directory_user.py](backend_v2/shared/domain/directory_user.py)

**หน้าที่:** Resolve ชื่อ/email ที่ frontend ส่งมาให้เป็น Cognito `sub` ก่อน save ลง DB

```
DirectoryUser (frozen dataclass): sub, email, name

resolve_recipient(value, users)
  ├── 1. exact sub match
  ├── 2. email match (case-insensitive)
  ├── 3. display name match (ต้อง unique 1 คน)
  │     └── หลายคนชื่อเหมือนกัน → ValueError "Recipient name is ambiguous"
  └── ไม่เจอเลย → ValueError "Unknown recipient"

resolve_recipients(values[], users)  → list[DirectoryUser]  (deduplicate by sub)
```

---

### [shared/ports](backend_v2/shared/ports/) — Interfaces

**หน้าที่:** Abstract contracts ที่ use cases depend on แทนที่จะ depend on concrete implementation  
ทำให้ test ใช้ InMemory mock ได้โดยไม่ต้องมี cloud

| Port | File | Methods |
|---|---|---|
| `DocumentRepositoryPort` | [document_repository.py](backend_v2/shared/ports/document_repository.py) | `get_by_id`, `find_all(page, page_size)`, `find_by_assigned_user(sub, page, page_size)`, `create`, `update`, `delete` |
| `FileStoragePort` | [file_storage.py](backend_v2/shared/ports/file_storage.py) | `save_file(name, bytes, content_type)`, `get_file(path)`, `delete_file(path)` |
| `UserDirectoryPort` | [user_directory.py](backend_v2/shared/ports/user_directory.py) | `list_users() → list[DirectoryUser]` |

---

### [shared/adapters](backend_v2/shared/adapters/) — Implementations

**หน้าที่:** Concrete implementation ที่ติดต่อกับ external systems จริง

#### [mongo_document_repository.py](backend_v2/shared/adapters/mongo_document_repository.py)

**หน้าที่:** Implement `DocumentRepositoryPort` บน MongoDB Atlas  
ใช้ `maxPoolSize=1` เพราะ Lambda container รัน 1 request ต่อครั้ง ป้องกัน connection exhaustion บน M0

```
MongoDocumentRepository
  ├── collection (lazy init)
  │     ├── MongoClient(maxPoolSize=1, connectTimeout=8s, serverSelectionTimeout=8s)
  │     └── create_index("assigned_to")  → เพิ่ม speed ให้ find_by_assigned_user
  │
  ├── find_all(filter, page, page_size)
  │     └── count_documents() + find().skip().limit()
  │
  ├── find_by_assigned_user(sub, page, page_size)
  │     └── find({"assigned_to": sub}).skip().limit()
  │
  ├── _to_domain(bson_dict)  → Document entity (handle legacy data formats)
  └── _to_mongo(document)    → BSON dict for insert/update
```

#### [s3_file_storage.py](backend_v2/shared/adapters/s3_file_storage.py)

**หน้าที่:** Implement `FileStoragePort` บน Amazon S3  
cache file ใน Lambda `/tmp` เพื่อ streaming โดยไม่ต้อง download ซ้ำในการ request เดียวกัน

```
S3FileStorageAdapter
  ├── save_file(name, bytes, content_type)
  │     ├── _sanitize_filename()  → ป้องกัน traversal, special chars
  │     ├── key = "uploads/<uuid>_<safe_name>"
  │     └── s3.put_object(Bucket, Key, Body, ContentType)
  │
  ├── get_file(file_path)
  │     ├── _evict_tmp_if_needed()  → ล้าง /tmp ถ้า > 200MB (LRU)
  │     ├── download_file(key, /tmp/uploads/<name>) ถ้ายังไม่มีใน cache
  │     └── return local Path
  │
  └── delete_file(file_path)
        ├── s3.delete_object()
        └── unlink local cache ถ้ามี
```

#### [cognito_user_directory.py](backend_v2/shared/adapters/cognito_user_directory.py)

**หน้าที่:** Implement `UserDirectoryPort` โดย query Cognito ListUsers API  
cache ผลลัพธ์ 300 วินาทีต่อ warm container เพื่อลด API call ที่ซ้ำซ้อน

```
CognitoUserDirectory
  ├── _cache: list[DirectoryUser] | None,  TTL = 300s
  └── list_users()
        ├── return cache ถ้ายังไม่หมดอายุ
        ├── paginator.paginate("list_users", UserPoolId)
        │     └── skip disabled users, extract sub + email + name
        ├── sort by (name.casefold(), sub)
        └── update cache → return list[DirectoryUser]
```

---

## Frontend

**หน้าที่:** Static HTML/CSS/JS ที่ host บน S3 ทำหน้าที่เป็น UI ส่ง HTTP request ไปยัง API  
Token เก็บและส่งได้ 2 วิธีคือ `Authorization: Bearer` header หรือ `auth_token` cookie

```
frontend/
  html/
    login.html          → POST /api/v1/auth/login
    staff_upload.html   → POST /api/v1/documents  (Admin: upload + register)
    lecturer_view.html  → GET  /api/v1/documents  (User: view assigned docs)
  css/
    styles.css
  js/
    (search: รับ trie JSON จาก GET /api/v1/search/trie → traverse client-side)
```

---

## Infrastructure

### Local Development — [docker-compose.yml](docker-compose.yml)

**หน้าที่:** รัน Flask app + MongoDB ด้วย command เดียว พร้อม health check และ auto-seed

```
services:
  app (Flask)
    build: Dockerfile
    ports: 5000:5000
    env:   MONGO_URI, UPLOAD_FOLDER, SEED_MOCK_USERS, SEED_MOCK_DOCUMENTS
    volumes: ./uploads:/app/uploads, ./frontend:/app/frontend
    depends_on: mongodb (healthcheck ผ่านก่อน)

  mongodb (mongo:7)
    ports:   27017:27017
    volumes: mongodb_data:/data/db
    healthcheck: mongosh ping every 10s
```

### Production Deployment — [aws_deploy/deploy_v2.py](aws_deploy/deploy_v2.py)

**หน้าที่:** Deploy Lambda ทั้ง 3 functions + API Gateway + Frontend ด้วย script เดียว

```
deploy_v2.py
  ├── build_v2_package()
  │     ├── uv pip install V2_DEPENDENCIES
  │     │     --python-platform x86_64-manylinux2014  ← ต้องใช้ glibc 2.17 สำหรับ Lambda AL2
  │     │     --only-binary :all:                     ← fail loudly ถ้า wheel ไม่มี
  │     ├── copy backend_v2/ tree
  │     └── zip → lambda_v2_package.zip
  │
  ├── upload zip → S3 (cs361-g3-documents-<account>)
  │
  ├── deploy_or_update_lambda() × 3
  │     config: 256MB RAM, timeout 15–20s, Runtime python3.11, Role LabRole
  │
  ├── configure_apigw_v2()
  │     ├── HTTP API v2 (Payload 2.0)
  │     ├── CORS: AllowCredentials=True, AllowHeaders ครอบคลุม Cookie
  │     └── route: ANY /api/v1/{auth,documents,search}/{proxy+} → integration
  │
  └── deploy_frontend_website() → S3 static website hosting

V2_DEPENDENCIES: pymongo, dnspython, python-dotenv, werkzeug, pyjwt[crypto]>=2.10.1
```

---

## Data Flow: Document Registration (V2)

```
Admin Browser
  POST /api/v1/documents   multipart/form-data: title, date, sender, receiver, file
  Authorization: Bearer <Cognito JWT>
  │
  ▼
API Gateway HTTP API v2
  │
  ▼
Lambda: cs361-g3-v2-documents  [handler.py]
  │
  ├─[1] authenticate(event)
  │       extract_token: Bearer header → cookies → Cookie header
  │       CognitoTokenVerifier.verify(token)
  │         → check alg=RS256, kid, JWKS sig, iss, aud, exp, token_use="id"
  │         → caller_from_claims() → Caller{sub, groups=["ADMIN"], ...}
  │
  ├─[2] require_admin(caller)
  │       "ADMIN" in caller.groups → ผ่าน, ไม่งั้น 403
  │
  ├─[3] _parse_multipart_body(event)
  │       → form_fields{title, date, sender, receiver}
  │       → file_info{file_name, file_bytes, content_type}
  │
  ├─[4] DocumentUseCases.register_document()  [use_cases.py]
  │       │
  │       ├─[4.1] resolve_recipient(receiver, users)  [directory_user.py]
  │       │         CognitoUserDirectory.list_users()  (cached 300s)
  │       │         match by sub / email / name → DirectoryUser{sub, name}
  │       │
  │       ├─[4.2] S3FileStorageAdapter.save_file()  [s3_file_storage.py]
  │       │         sanitize filename → uuid key
  │       │         s3.put_object(uploads/<uuid>_<name>)
  │       │
  │       ├─[4.3] Document(assigned_to=[sub], status=ASSIGNED)  [document.py]
  │       │         assign_recipients() → transition RECEIVED→ASSIGNED
  │       │         append StatusLogEntry(changed_by=caller.email)
  │       │
  │       └─[4.4] MongoDocumentRepository.create()  [mongo_document_repository.py]
  │                 insert_one() → document.id = inserted_id
  │                 [rollback] delete S3 file ถ้า insert ล้มเหลว
  │
  └─[5] return 201 {"document": {...}}
```

---

## Data Flow: Document List (V2)

```
User Browser
  GET /api/v1/documents?page=1&page_size=20
  Cookie: auth_token=<Cognito JWT>
  │
  ▼
API Gateway
  │
  ▼
Lambda: cs361-g3-v2-documents  [handler.py]
  │
  ├─[1] authenticate(event)
  │       extract_token: cookies → "auth_token=<token>"
  │       verify → Caller{sub="00000000-...", groups=["USER"], is_admin=False}
  │
  ├─[2] DocumentUseCases.list_documents(sub, is_admin=False, page=1, page_size=20)
  │       │
  │       └─ MongoDocumentRepository.find_by_assigned_user(sub, page=1, page_size=20)
  │               query: {"assigned_to": sub}  ← indexed field
  │               count_documents() → total
  │               find().skip(0).limit(20)
  │               → [Document, ...]
  │
  └─[3] return 200 {
              "documents": [...],
              "count": 3,
              "total": 3,
              "page": 1,
              "page_size": 20,
              "total_pages": 1
            }
```
