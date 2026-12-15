from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.admin_security_events import router as admin_security_events_router
from app.authentication import router as authentication_router
from app.case_agent_reviews import router as case_agent_reviews_router
from app.case_assistant import router as case_assistant_router
from app.case_audit import router as case_audit_router
from app.case_documents import router as case_documents_router
from app.case_extractions import router as case_extractions_router
from app.case_handoffs import router as case_handoffs_router
from app.case_issues import router as case_issues_router
from app.case_ontology import router as case_ontology_router
from app.case_reviews import router as case_reviews_router
from app.case_samples import router as samples_router
from app.case_slide_quality import router as case_slide_quality_router
from app.case_timeline import router as case_timeline_router
from app.cases import router as cases_router
from app.doctor_applications import router as doctor_applications_router
from app.doctor_assistant import router as doctor_assistant_router
from app.email_verification import router as email_verification_router
from app.passwords import router as password_router
from app.registration import router
from app.sessions import router as sessions_router
from app.workbenches import router as workbenches_router

app = FastAPI(title="跨院病理复核与诊疗资料接力系统", version="0.1.0")
app.include_router(router)
app.include_router(email_verification_router)
app.include_router(authentication_router)
app.include_router(doctor_applications_router)
app.include_router(password_router)
app.include_router(sessions_router)
app.include_router(admin_security_events_router)
app.include_router(case_audit_router)
app.include_router(cases_router)
app.include_router(case_documents_router)
app.include_router(case_extractions_router)
app.include_router(case_ontology_router)
app.include_router(case_slide_quality_router)
app.include_router(samples_router)
app.include_router(case_issues_router)
app.include_router(case_reviews_router)
app.include_router(case_agent_reviews_router)
app.include_router(case_assistant_router)
app.include_router(doctor_assistant_router)
app.include_router(case_timeline_router)
app.include_router(case_handoffs_router)
app.include_router(workbenches_router)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, error: RequestValidationError) -> JSONResponse:
    # Errors can contain the original request body or a submitted password.
    safe_errors = [
        {"loc": item["loc"], "type": item["type"]}
        for item in error.errors()
    ]
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": safe_errors})
