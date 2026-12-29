import pymongo
from pymongo import MongoClient, TEXT, ASCENDING, DESCENDING

# MongoDB Local or Atlas Connection
MONGO_URI = "mongodb://localhost:27017/"
client = MongoClient(MONGO_URI)

db = client["klu_library_db"]

# Collections
resources_col = db["resources"]
circulation_col = db["circulation"]
waitlist_col = db["waitlist"]
notifications_col = db["notifications"]

def init_db():
    # 1. Text Indexing for lightning-fast search on title, abstract, keywords
    resources_col.create_index([
        ("title", TEXT),
        ("abstract", TEXT),
        ("keywords", TEXT),
        ("author_or_guide", TEXT)
    ], name="resource_text_index")

    # 2. Compound Indexing for fast Availability & Category Lookup
    resources_col.create_index([
        ("category", ASCENDING),
        ("available_copies", ASCENDING)
    ], name="category_availability_idx")

    # 3. Indexing Circulation tracking by student & status
    circulation_col.create_index([
        ("student_id", ASCENDING),
        ("status", ASCENDING)
    ], name="student_circulation_idx")

    print("MongoDB Collections and Indexes initialized successfully!")

if __name__ == "__main__":
    init_db()