from fastapi import APIRouter, HTTPException, Depends, Request, Response, UploadFile, File
from fastapi.security import HTTPBearer
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import uuid
import logging

from database import db
from auth import get_current_user, require_permission, check_permission, hash_password, verify_password, create_token, get_user_permissions
from helpers.lookup import find_employee_by_email
from config import DOCUMENT_CATEGORIES
from models import DocumentUpload, EmployeeDocument

logger = logging.getLogger(__name__)
router = APIRouter()

# ==================== DOCUMENT MANAGEMENT ENDPOINTS ====================

@router.get("/document-categories")
async def get_document_categories():
    """Get all document categories and types"""
    return DOCUMENT_CATEGORIES

@router.post("/documents")
async def upload_document(doc_data: DocumentUpload, current_user: dict = Depends(get_current_user)):
    """Upload a document for the current employee"""
    # Find the employee record for the current user
    employee = await find_employee_by_email(current_user.get("email"))
    if not employee:
        raise HTTPException(status_code=404, detail="Employee record not found. Please contact HR.")
    
    # Validate category
    if doc_data.category not in DOCUMENT_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Invalid category. Must be one of: {list(DOCUMENT_CATEGORIES.keys())}")
    
    # Validate document type
    valid_types = DOCUMENT_CATEGORIES[doc_data.category]["types"]
    if doc_data.document_type not in valid_types:
        raise HTTPException(status_code=400, detail=f"Invalid document type for category '{doc_data.category}'")
    
    # Check file size (limit to 5MB base64)
    if len(doc_data.file_data) > 7 * 1024 * 1024:  # ~5MB after base64 encoding
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit")
    
    # Create document record
    document = EmployeeDocument(
        employee_id=employee["employee_id"],
        entity_id=employee.get("entity_id", ""),
        department=employee.get("department", ""),
        category=doc_data.category,
        document_type=doc_data.document_type,
        document_name=doc_data.document_name,
        file_name=doc_data.file_name,
        file_data=doc_data.file_data,
        file_size=len(doc_data.file_data),
        mime_type=doc_data.mime_type
    )
    
    doc_dict = document.model_dump()
    await db.employee_documents.insert_one(doc_dict)
    
    # Return without file_data for response
    doc_dict.pop("file_data", None)
    doc_dict.pop("_id", None)
    return {"message": "Document uploaded successfully", "document": doc_dict}

@router.get("/documents")
async def get_documents(employee_id: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Get documents - employees see their own, HOD/Principal/HR see their jurisdiction"""
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    user_department = current_user.get("department")
    
    query = {}
    
    if user_role == "employee":
        # Employees can only see their own documents
        employee = await find_employee_by_email(current_user.get("email"))
        if not employee:
            return []
        query["employee_id"] = employee["employee_id"]
    elif user_role == "hod":
        # HOD can see documents from their department
        if employee_id:
            emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
            if emp and emp.get("department") == user_department:
                query["employee_id"] = employee_id
            else:
                raise HTTPException(status_code=403, detail="Access denied - employee not in your department")
        else:
            query["department"] = user_department
    elif user_role in ["principal", "dean"]:
        # Principal can see documents from their entity
        if employee_id:
            emp = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
            if emp and emp.get("entity_id") == user_entity:
                query["employee_id"] = employee_id
            else:
                raise HTTPException(status_code=403, detail="Access denied - employee not in your entity")
        else:
            query["entity_id"] = user_entity
    elif user_role in ["hr", "admin", "super_admin"]:
        # HR/Admin can see all documents in their entity, Super Admin sees all
        if employee_id:
            query["employee_id"] = employee_id
        elif user_role != "super_admin":
            query["entity_id"] = user_entity
    else:
        return []
    
    documents = await db.employee_documents.find(query, {"_id": 0, "file_data": 0}).to_list(500)
    return documents

@router.get("/documents/{document_id}")
async def get_document(document_id: str, current_user: dict = Depends(get_current_user)):
    """Get a specific document with file data"""
    document = await db.employee_documents.find_one({"document_id": document_id}, {"_id": 0})
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Check access
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    user_department = current_user.get("department")
    
    if user_role == "employee":
        employee = await find_employee_by_email(current_user.get("email"))
        if not employee or document["employee_id"] != employee["employee_id"]:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user_role == "hod":
        if document.get("department") != user_department:
            raise HTTPException(status_code=403, detail="Access denied - employee not in your department")
    elif user_role in ["principal", "dean"]:
        if document.get("entity_id") != user_entity:
            raise HTTPException(status_code=403, detail="Access denied - employee not in your entity")
    elif user_role == "hr":
        if document.get("entity_id") != user_entity:
            raise HTTPException(status_code=403, detail="Access denied - employee not in your entity")
    # Super Admin and Admin have full access
    
    return document

@router.delete("/documents/{document_id}")
async def delete_document(document_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a document - only owner or admin can delete"""
    document = await db.employee_documents.find_one({"document_id": document_id}, {"_id": 0})
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    
    user_role = current_user.get("role")
    
    # Check if user can delete
    if user_role == "employee":
        employee = await find_employee_by_email(current_user.get("email"))
        if not employee or document["employee_id"] != employee["employee_id"]:
            raise HTTPException(status_code=403, detail="Access denied - you can only delete your own documents")
    elif user_role not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Access denied - only HR/Admin can delete other's documents")
    
    await db.employee_documents.delete_one({"document_id": document_id})
    return {"message": "Document deleted successfully"}

@router.put("/documents/{document_id}/verify")
async def verify_document(document_id: str, current_user: dict = Depends(get_current_user)):
    """Verify a document - only HR/Admin can verify"""
    user_role = current_user.get("role")
    if user_role not in ["hr", "admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only HR/Admin can verify documents")
    
    document = await db.employee_documents.find_one({"document_id": document_id}, {"_id": 0})
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    
    await db.employee_documents.update_one(
        {"document_id": document_id},
        {"$set": {
            "is_verified": True,
            "verified_by": current_user.get("user_id"),
            "verified_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        }}
    )
    
    return {"message": "Document verified successfully"}

@router.get("/employees/{employee_id}/documents")
async def get_employee_documents(employee_id: str, current_user: dict = Depends(get_current_user)):
    """Get all documents for a specific employee"""
    # Verify access
    user_role = current_user.get("role")
    user_entity = current_user.get("entity_id")
    user_department = current_user.get("department")
    
    employee = await db.employees.find_one({"employee_id": employee_id}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found")
    
    # Access check
    if user_role == "employee":
        my_emp = await find_employee_by_email(current_user.get("email"))
        if not my_emp or my_emp["employee_id"] != employee_id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user_role == "hod":
        if employee.get("department") != user_department:
            raise HTTPException(status_code=403, detail="Access denied - employee not in your department")
    elif user_role in ["principal", "dean"]:
        if employee.get("entity_id") != user_entity:
            raise HTTPException(status_code=403, detail="Access denied - employee not in your entity")
    elif user_role == "hr":
        if employee.get("entity_id") != user_entity:
            raise HTTPException(status_code=403, detail="Access denied - employee not in your entity")
    
    documents = await db.employee_documents.find(
        {"employee_id": employee_id}, 
        {"_id": 0, "file_data": 0}
    ).to_list(100)
    
    # Group by category
    categorized = {}
    for doc in documents:
        cat = doc.get("category", "other")
        if cat not in categorized:
            categorized[cat] = []
        categorized[cat].append(doc)
    
    return {
        "employee_id": employee_id,
        "employee_name": f"{employee.get('first_name', '')} {employee.get('last_name', '')}",
        "total_documents": len(documents),
        "documents_by_category": categorized,
        "all_documents": documents
    }

