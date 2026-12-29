
from fastapi import FastAPI, Request, Form, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from datetime import datetime, timedelta
from bson import ObjectId
from bson.errors import InvalidId
import database as db
import csv
import io

app = FastAPI(title="KLU Smart Library System")

templates = Jinja2Templates(directory="templates")

DAILY_FINE_RATE = 5  # ₹5 per overdue day


# ---------------- HELPER FUNCTIONS ----------------

def serialize_doc(doc):
    if doc:
        doc["_id"] = str(doc["_id"])
        if "resource_id" in doc and isinstance(doc["resource_id"], ObjectId):
            doc["resource_id"] = str(doc["resource_id"])
    return doc


def error_response(status_code, message):
    return JSONResponse(
        status_code=status_code,
        content={"status": "error", "message": message}
    )


def get_object_id(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def overdue_details(due_date, reference_date=None):
    reference_date = reference_date or datetime.now()
    overdue_days = max(0, (reference_date - due_date).days)
    fine = overdue_days * DAILY_FINE_RATE
    return overdue_days, fine


def get_waitlist_entries_for_resource(doc):
    raw_id = doc["_id"]
    str_id = str(raw_id)
    obj_id = raw_id if isinstance(raw_id, ObjectId) else get_object_id(str_id)

    id_conditions = [{"resource_id": str_id}]
    if obj_id is not None:
        id_conditions.append({"resource_id": obj_id})

    entries = list(db.waitlist_col.find({"$or": id_conditions}))

    if not entries and doc.get("title"):
        entries = list(db.waitlist_col.find({"resource_title": doc["title"]}))

    return entries


# ---------------- DATABASE STARTUP ----------------

@app.on_event("startup")
def startup_db():
    db.init_db()


# ---------------- PAGE ROUTES ----------------

@app.get("/", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {})


@app.get("/student", response_class=HTMLResponse)
def student_dashboard(request: Request, student_id: str = "STD101"):
    return templates.TemplateResponse(request, "student.html", {"student_id": student_id})


@app.get("/librarian", response_class=HTMLResponse)
def librarian_dashboard(request: Request):
    return templates.TemplateResponse(request, "librarian.html", {})


# ---------------- RESOURCE SEARCH & WAITING LIST COUNT ----------------

@app.get("/api/resources/search")
def search_resources(q: str = "", category: str = "ALL"):
    query = {}
    if q.strip():
        obj_id = get_object_id(q.strip())
        if obj_id:
            query = {"_id": obj_id}
        else:
            query["$text"] = {"$search": q.strip()}

    if category != "ALL":
        query["category"] = category

    cursor = db.resources_col.find(query)
    results = []
    for doc in cursor:
        waitlist_entries = get_waitlist_entries_for_resource(doc)
        waitlist_count = len(waitlist_entries)
        serialized = serialize_doc(doc)
        serialized["has_waitlist"] = waitlist_count > 0
        serialized["waitlist_count"] = waitlist_count
        results.append(serialized)

    return {"status": "success", "count": len(results), "data": results}


@app.get("/api/resources/qr/{resource_id}")
def get_resource_by_qr(resource_id: str):
    obj_id = get_object_id(resource_id)
    if not obj_id:
        return error_response(400, "Invalid QR Code / Resource ID.")
    resource = db.resources_col.find_one({"_id": obj_id})
    if not resource:
        return error_response(404, "Resource not found via QR scan.")
    return {"status": "success", "data": serialize_doc(resource)}


# ---------------- ADD RESOURCE ----------------

@app.post("/api/resources/add")
def add_resource(
    title: str = Form(...),
    category: str = Form(...),
    author_or_guide: str = Form(...),
    department: str = Form("CSE"),
    rack_location: str = Form("Rack A-1"),
    total_copies: int = Form(1),
    abstract: str = Form(""),
    pdf_url: str = Form("")
):
    if not title.strip():
        return error_response(400, "Title is required.")
    if total_copies < 1:
        return error_response(400, "Total copies must be at least 1.")

    resource = {
        "title": title.strip(),
        "category": category,
        "author_or_guide": author_or_guide,
        "department": department.strip().upper(),
        "rack_location": rack_location.strip() or "Rack A-1",
        "total_copies": total_copies,
        "available_copies": total_copies,
        "abstract": abstract.strip(),
        "pdf_url": pdf_url.strip() or None,
        "created_at": datetime.now()
    }
    result = db.resources_col.insert_one(resource)
    return {"status": "success", "message": "Resource Added", "id": str(result.inserted_id)}


# ---------------- CSV BULK UPLOAD ----------------

@app.post("/api/resources/upload-csv")
async def upload_csv(file: UploadFile = File(...)):
    try:
        contents = await file.read()
        decoded = contents.decode("utf-8")
        reader = csv.DictReader(io.StringIO(decoded))

        imported_count = 0
        default_racks = ["Rack A-1", "Rack A-2", "Rack B-1", "Rack B-2", "Rack C-1", "Rack L-1"]

        for idx, row in enumerate(reader):
            title = row.get("title") or row.get("Title")
            if not title:
                continue

            category = row.get("category") or row.get("Category") or "PHYSICAL_BOOK"
            author = row.get("author_or_guide") or row.get("Author") or "KLU Faculty"
            dept = (row.get("department") or row.get("Department") or "CSE").upper()
            rack = row.get("rack_location") or row.get("Rack") or default_racks[idx % len(default_racks)]
            try:
                copies = int(row.get("total_copies") or row.get("Copies") or 3)
            except ValueError:
                copies = 3

            resource = {
                "title": title.strip(),
                "category": category.strip(),
                "author_or_guide": author.strip(),
                "department": dept.strip(),
                "rack_location": rack.strip(),
                "total_copies": copies,
                "available_copies": copies,
                "abstract": row.get("abstract", "").strip(),
                "pdf_url": row.get("pdf_url", "").strip() or None,
                "created_at": datetime.now()
            }
            db.resources_col.insert_one(resource)
            imported_count += 1

        return {"status": "success", "message": f"Successfully imported {imported_count} books with automatic availability & rack allocation!"}
    except Exception as e:
        return error_response(400, f"CSV Parsing Error: {str(e)}")


# ---------------- ADD EXTRA COPIES FOR AVAILABLE BOOKS ----------------

@app.post("/api/resources/add-copies/{resource_id}")
def add_extra_copies(resource_id: str, extra_copies: int = Form(1)):
    res_obj_id = get_object_id(resource_id)
    if not res_obj_id:
        return error_response(400, "Invalid resource ID.")
    resource = db.resources_col.find_one({"_id": res_obj_id})
    if not resource:
        return error_response(404, "Resource not found.")
    if extra_copies < 1:
        return error_response(400, "Extra copies must be at least 1.")

    db.resources_col.update_one(
        {"_id": res_obj_id},
        {"$inc": {"total_copies": extra_copies, "available_copies": extra_copies}}
    )
    return {"status": "success", "message": f"Successfully added {extra_copies} extra copies to '{resource['title']}'!"}


# ---------------- ISSUE BOOK ----------------

@app.post("/api/circulation/issue")
def issue_book(
    student_id: str = Form(...),
    department: str = Form("CSE"),
    resource_id: str = Form(...),
    custom_due_date: str = Form(None)
):
    student_id = student_id.strip()
    if not student_id:
        return error_response(400, "Student ID is required.")

    active_issues = list(db.circulation_col.find({
        "student_id": {"$regex": f"^{student_id}$", "$options": "i"},
        "status": "ISSUED"
    }))
    total_pending_fine = 0
    now = datetime.now()
    for issue in active_issues:
        due_date = issue.get("due_date")
        if due_date and now > due_date:
            _, est_fine = overdue_details(due_date, now)
            total_pending_fine += est_fine

    if total_pending_fine > 0:
        return error_response(400, f"❌ Issue Blocked! Student {student_id} has unpaid overdue fines of ₹{total_pending_fine}.")

    res_obj_id = get_object_id(resource_id)
    if res_obj_id is None:
        return error_response(400, f"Invalid resource ID / QR code: {resource_id}")

    resource = db.resources_col.find_one({"_id": res_obj_id})
    if not resource:
        return error_response(404, "Resource not found in database.")

    if resource.get("available_copies", 0) <= 0:
        return error_response(400, "❌ No available copies left! Please join waiting list.")

    updated = db.resources_col.update_one(
        {"_id": res_obj_id, "available_copies": {"$gt": 0}},
        {"$inc": {"available_copies": -1}}
    )

    if updated.modified_count == 0:
        return error_response(400, "Failed to update available copies. Out of stock.")

    issue_date = datetime.now()
    if custom_due_date and custom_due_date.strip():
        try:
            due_date = datetime.strptime(custom_due_date.strip(), "%Y-%m-%d")
        except ValueError:
            due_date = issue_date + timedelta(days=14)
    else:
        due_date = issue_date + timedelta(days=14)

    circ_record = {
        "student_id": student_id,
        "department": department,
        "resource_id": res_obj_id,
        "resource_title": resource["title"],
        "issue_date": issue_date,
        "due_date": due_date,
        "return_date": None,
        "fine_amount": 0.0,
        "status": "ISSUED"
    }

    try:
        result = db.circulation_col.insert_one(circ_record)
    except Exception as e:
        db.resources_col.update_one({"_id": res_obj_id}, {"$inc": {"available_copies": 1}})
        return error_response(500, f"Database error during issue: {str(e)}")

    return {
        "status": "success",
        "circulation_id": str(result.inserted_id),
        "message": f"Successfully issued to {student_id}. Due Date: {due_date.strftime('%Y-%m-%d')}"
    }


# ---------------- RETURN BOOK ----------------

@app.post("/api/circulation/return")
def return_book(circulation_id: str = Form(...)):
    circ_obj_id = get_object_id(circulation_id)
    if circ_obj_id is None:
        return error_response(400, "Invalid circulation ID.")

    circ = db.circulation_col.find_one({"_id": circ_obj_id, "status": "ISSUED"})
    if not circ:
        return error_response(404, "Active borrowing record not found.")

    return_date = datetime.now()
    overdue_days, fine = overdue_details(circ["due_date"], return_date)

    result = db.circulation_col.update_one(
        {"_id": circ_obj_id, "status": "ISSUED"},
        {"$set": {"return_date": return_date, "fine_amount": fine, "status": "RETURNED"}}
    )

    if result.modified_count == 0:
        return error_response(409, "This book has already been returned.")

    res_id = circ["resource_id"]
    db.resources_col.update_one({"_id": res_id}, {"$inc": {"available_copies": 1}})

    return {
        "status": "success",
        "message": f"Returned successfully! Fine Amount: ₹{fine}",
        "overdue_days": overdue_days,
        "fine": fine
    }


# ---------------- JOIN WAITING LIST ROUTE ----------------

@app.post("/api/waitlist/join")
def join_waitlist(student_id: str = Form(...), resource_id: str = Form(...)):
    student_id = student_id.strip()
    res_obj_id = get_object_id(resource_id)
    if not student_id or not res_obj_id:
        return error_response(400, "Invalid Student ID or Resource ID.")

    resource = db.resources_col.find_one({"_id": res_obj_id})
    if not resource:
        return error_response(404, "Resource not found.")

    existing = db.waitlist_col.find_one({
        "student_id": {"$regex": f"^{student_id}$", "$options": "i"},
        "$or": [
            {"resource_id": res_obj_id},
            {"resource_id": str(res_obj_id)},
            {"resource_title": resource["title"]}
        ]
    })
    if existing:
        return error_response(400, "You are already in the waiting list for this item.")

    db.waitlist_col.insert_one({
        "student_id": student_id,
        "resource_id": res_obj_id,
        "resource_title": resource["title"],
        "created_at": datetime.now()
    })

    return {"status": "success", "message": f"Successfully joined waiting list for '{resource['title']}'!"}


# ---------------- ONLINE FINE PAYMENT API ----------------

@app.post("/api/student/pay-fine")
def pay_student_fine(student_id: str = Form(...)):
    student_id = student_id.strip()
    active_issues = list(db.circulation_col.find({
        "student_id": {"$regex": f"^{student_id}$", "$options": "i"},
        "status": "ISSUED"
    }))
    now = datetime.now()

    fines_cleared = 0
    for issue in active_issues:
        due_date = issue.get("due_date")
        if due_date and now > due_date:
            _, est_fine = overdue_details(due_date, now)
            if est_fine > 0:
                db.circulation_col.update_one(
                    {"_id": issue["_id"]},
                    {"$set": {"due_date": now}}
                )
                fines_cleared += est_fine

    return {"status": "success", "message": f"Successfully paid online fine of ₹{fines_cleared} via UPI / Gateway!"}


# ---------------- STUDENT SUMMARY ----------------

@app.get("/api/student/summary/{student_id}")
def get_student_summary(student_id: str):
    student_id = student_id.strip()
    borrowings = list(db.circulation_col.find({
        "student_id": {"$regex": f"^{student_id}$", "$options": "i"},
        "status": "ISSUED"
    }))
    notifications = list(db.notifications_col.find({
        "student_id": {"$regex": f"^{student_id}$", "$options": "i"}
    }).sort("created_at", -1))
    now = datetime.now()

    for item in borrowings:
        serialize_doc(item)
        res_doc = db.resources_col.find_one({"_id": get_object_id(item["resource_id"])})
        if res_doc:
            item["pdf_url"] = res_doc.get("pdf_url")
            item["abstract"] = res_doc.get("abstract", "")
            item["category"] = res_doc.get("category", "PHYSICAL_BOOK")

        overdue_days, estimated_fine = overdue_details(item["due_date"], now)
        item["overdue_days"] = overdue_days
        item["estimated_fine"] = estimated_fine

    for notif in notifications:
        serialize_doc(notif)

    return {"borrowings": borrowings, "notifications": notifications}


# ---------------- ACTIVE CIRCULATIONS ----------------

@app.get("/api/circulation/active")
def active_circulations():
    records = list(db.circulation_col.find({"status": "ISSUED"}))
    now = datetime.now()
    for item in records:
        serialize_doc(item)
        overdue_days, current_fine = overdue_details(item["due_date"], now)
        item["overdue_days"] = overdue_days
        item["current_fine"] = current_fine
    return {"status": "success", "count": len(records), "data": records}


# ---------------- ANALYTICS & RECOMMENDATIONS ----------------

@app.get("/api/analytics/dashboard")
def get_library_analytics():
    pipeline_popular = [
        {"$group": {"_id": "$resource_title", "borrow_count": {"$sum": 1}}},
        {"$sort": {"borrow_count": -1}},
        {"$limit": 5}
    ]
    popular_books = list(db.circulation_col.aggregate(pipeline_popular))

    pipeline_dept = [
        {"$group": {"_id": "$department", "total": {"$sum": 1}}},
        {"$sort": {"total": -1}}
    ]
    dept_stats = list(db.circulation_col.aggregate(pipeline_dept))

    high_demand_resources = list(db.resources_col.find({"available_copies": 0}).limit(5))
    serialized_demand = [serialize_doc(res) for res in high_demand_resources]

    return {
        "status": "success",
        "popular_books": popular_books,
        "department_stats": dept_stats,
        "demand_predictions": serialized_demand
    }


# ---------------- RESTOCK & NOTIFICATIONS ----------------

@app.post("/api/resources/restock/{resource_id}")
def restock_resource(resource_id: str, additional_copies: int = Form(3), notify: bool = Form(True)):
    res_obj_id = get_object_id(resource_id)
    if not res_obj_id:
        return error_response(400, "Invalid resource ID.")
    resource = db.resources_col.find_one({"_id": res_obj_id})
    if not resource:
        return error_response(404, "Resource not found.")

    db.resources_col.update_one(
        {"_id": res_obj_id},
        {"$inc": {"total_copies": additional_copies, "available_copies": additional_copies}}
    )

    notified_students = []
    if notify:
        waitlist_entries = get_waitlist_entries_for_resource(resource)
        entry_ids = [e["_id"] for e in waitlist_entries if "_id" in e]
        for entry in waitlist_entries:
            s_id = entry["student_id"]
            notified_students.append(s_id)
            db.notifications_col.insert_one({
                "student_id": s_id,
                "message": f"🔔 Restock Alert! '{resource['title']}' has been restocked with {additional_copies} new copies and is now available for issue.",
                "created_at": datetime.now(),
                "is_read": False
            })
        if entry_ids:
            db.waitlist_col.delete_many({"_id": {"$in": entry_ids}})

    updated_res = db.resources_col.find_one({"_id": res_obj_id})
    msg = f"Restocked {additional_copies} copies successfully!"
    if notify and notified_students:
        msg += f" Notified {len(notified_students)} waiting students."
    return {
        "status": "success",
        "message": msg,
        "available_copies": updated_res["available_copies"],
        "notified_students": notified_students
    }