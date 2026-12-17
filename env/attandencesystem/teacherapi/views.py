import json
from datetime import date
from functools import wraps

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from academics.models import (
    AttendanceRecord,
    AttendanceSession,
    Section,
    Student,
    Teacher,
    TeachingAssignment,
)


User = get_user_model()
ATTENDANCE_STATUSES = {choice[0] for choice in AttendanceRecord.STATUS_CHOICES}
SESSION_STATUSES = {choice[0] for choice in AttendanceSession.STATUS_CHOICES}


def _error(detail, status=400, code="invalid_request"):
    return JsonResponse({"error": code, "detail": detail}, status=status)


def _read_json(request):
    if request.content_type != "application/json":
        return None, _error("Content-Type must be application/json.")
    try:
        payload = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, _error("Request body must contain valid JSON.")
    if not isinstance(payload, dict):
        return None, _error("Request body must be a JSON object.")
    return payload, None


def _teacher_for_user(user):
    try:
        teacher = user.teacher_profile
    except Teacher.DoesNotExist:
        return None
    if not teacher.is_active:
        return None
    return teacher


def teacher_api(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _error(
                "Authentication is required.",
                status=401,
                code="authentication_required",
            )
        if not request.user.is_active or request.user.role != "TEACHER":
            return _error(
                "An active teacher account is required.",
                status=403,
                code="teacher_access_required",
            )
        teacher = _teacher_for_user(request.user)
        if teacher is None:
            return _error(
                "An active teacher profile is required.",
                status=403,
                code="teacher_access_required",
            )
        request.teacher = teacher
        return view(request, *args, **kwargs)

    return wrapped


def _teacher_sections(teacher):
    return Section.objects.filter(
        is_active=True,
        class_obj__is_active=True,
        teaching_assignments__teacher=teacher,
        teaching_assignments__is_active=True,
    ).select_related(
        "class_obj__program",
        "class_obj__session",
    ).distinct()


def _section_data(section, student_count=None):
    data = {
        "id": section.pk,
        "name": section.name,
        "capacity": section.capacity,
        "class": {
            "id": section.class_obj_id,
            "year": section.class_obj.year,
            "year_display": section.class_obj.get_year_display(),
            "program": {
                "id": section.class_obj.program_id,
                "name": section.class_obj.program.name,
            },
            "academic_session": {
                "id": section.class_obj.session_id,
                "name": section.class_obj.session.name,
            },
        },
    }
    if student_count is not None:
        data["active_student_count"] = student_count
    return data


def _student_data(student):
    return {
        "id": student.pk,
        "roll_number": student.roll_number,
        "name": student.name,
        "image_url": student.image.url if student.image else None,
    }


def _attendance_counts(records):
    return {
        "student_count": records.count(),
        "present_count": records.filter(status="PRESENT").count(),
        "absent_count": records.filter(status="ABSENT").count(),
        "leave_count": records.filter(status="LEAVE").count(),
    }


def _session_data(session, counts=None):
    records = session.records.all()
    if counts is None:
        counts = _attendance_counts(records)
    return {
        "id": session.pk,
        "date": session.date.isoformat(),
        "status": session.status,
        "section": _section_data(session.section),
        "taken_by": {
            "id": session.taken_by_id,
            "name": session.taken_by.user.get_full_name()
            or session.taken_by.user.username,
        },
        **counts,
    }


def _parse_date(raw_value, field_name):
    try:
        parsed = date.fromisoformat(raw_value)
    except (TypeError, ValueError):
        return None, _error(f"{field_name} must be a valid YYYY-MM-DD date.")
    return parsed, None


@require_GET
@ensure_csrf_cookie
def csrf_token(request):
    return JsonResponse({"csrf_token": get_token(request)})


@require_POST
def login_api(request):
    payload, error = _read_json(request)
    if error:
        return error

    username = payload.get("username")
    password = payload.get("password")
    if (
        not isinstance(username, str)
        or not username
        or not isinstance(password, str)
        or not password
    ):
        return _error("username and password are required.")

    user = authenticate(request, username=username, password=password)
    if user is None or not user.is_active or user.role != "TEACHER":
        return _error(
            "Invalid teacher username or password.",
            status=401,
            code="invalid_credentials",
        )
    teacher = _teacher_for_user(user)
    if teacher is None:
        return _error(
            "An active teacher profile is required.",
            status=403,
            code="teacher_access_required",
        )

    login(request, user)
    return JsonResponse({
        "user": {
            "id": user.pk,
            "username": user.get_username(),
            "first_name": user.first_name or "",
            "last_name": user.last_name or "",
            "email": user.email or "",
            "role": user.role,
        },
        "teacher": {
            "id": teacher.pk,
            "employee_id": teacher.employee_id,
        },
        "csrf_token": get_token(request),
    })


@require_POST
@teacher_api
def logout_api(request):
    logout(request)
    return JsonResponse({"detail": "Signed out."})


@require_GET
@teacher_api
def current_user(request):
    user = request.user
    teacher = request.teacher
    return JsonResponse({
        "user": {
            "id": user.pk,
            "username": user.get_username(),
            "first_name": user.first_name or "",
            "last_name": user.last_name or "",
            "email": user.email or "",
            "role": user.role,
        },
        "teacher": {
            "id": teacher.pk,
            "employee_id": teacher.employee_id,
            "qualification": teacher.qualification,
            "joining_date": (
                teacher.joining_date.isoformat() if teacher.joining_date else None
            ),
            "phone": teacher.phone,
        },
    })


@require_GET
@teacher_api
def dashboard(request):
    sections = _teacher_sections(request.teacher)
    today_sessions = AttendanceSession.objects.filter(
        section__in=sections,
        taken_by=request.teacher,
        date=timezone.localdate(),
    ).annotate(
        present_count=Count("records", filter=Q(records__status="PRESENT")),
        absent_count=Count("records", filter=Q(records__status="ABSENT")),
        leave_count=Count("records", filter=Q(records__status="LEAVE")),
    ).select_related(
        "section__class_obj__program",
        "section__class_obj__session",
        "taken_by__user",
    )
    summary = {
        "section_count": sections.count(),
        "active_student_count": Student.objects.filter(
            section__in=sections,
            status="ACTIVE",
        ).count(),
        "session_count": today_sessions.count(),
        "draft_count": today_sessions.filter(status="DRAFT").count(),
        "submitted_count": today_sessions.filter(status="SUBMITTED").count(),
        "locked_count": today_sessions.filter(status="LOCKED").count(),
        "present_count": sum(session.present_count for session in today_sessions),
        "absent_count": sum(session.absent_count for session in today_sessions),
        "leave_count": sum(session.leave_count for session in today_sessions),
    }
    return JsonResponse({
        "date": timezone.localdate().isoformat(),
        "summary": summary,
        "today_sessions": [
            _session_data(
                session,
                {
                    "student_count": session.records.count(),
                    "present_count": session.present_count,
                    "absent_count": session.absent_count,
                    "leave_count": session.leave_count,
                },
            )
            for session in today_sessions
        ],
    })


@require_GET
@teacher_api
def assignments(request):
    queryset = TeachingAssignment.objects.filter(
        teacher=request.teacher,
        is_active=True,
        section__is_active=True,
        section__class_obj__is_active=True,
    ).select_related(
        "section__class_obj__program",
        "section__class_obj__session",
        "class_subject__subject",
    ).order_by("section__class_obj__program__name", "section__name", "class_subject__subject__name")

    return JsonResponse({
        "results": [
            {
                "id": assignment.pk,
                "section": _section_data(assignment.section),
                "subject": {
                    "id": assignment.class_subject.subject_id,
                    "name": assignment.class_subject.subject.name,
                    "code": assignment.class_subject.subject.code,
                },
            }
            for assignment in queryset
        ],
    })


@require_GET
@teacher_api
def sections(request):
    queryset = _teacher_sections(request.teacher).annotate(
        active_student_count=Count(
            "students",
            filter=Q(students__status="ACTIVE"),
            distinct=True,
        )
    ).order_by("class_obj__program__name", "name")
    return JsonResponse({
        "results": [
            _section_data(section, section.active_student_count)
            for section in queryset
        ],
    })


@require_GET
@teacher_api
def section_students(request, section_id):
    section = _teacher_sections(request.teacher).filter(pk=section_id).first()
    if section is None:
        return _error("Section not found.", status=404, code="not_found")

    students = Student.objects.filter(
        section=section,
        status="ACTIVE",
    ).order_by("roll_number")
    return JsonResponse({
        "section": _section_data(section, students.count()),
        "results": [_student_data(student) for student in students],
    })


@require_http_methods(["GET", "POST"])
@teacher_api
def section_attendance(request, section_id, attendance_date):
    section = _teacher_sections(request.teacher).filter(pk=section_id).first()
    if section is None:
        return _error("Section not found.", status=404, code="not_found")
    selected_date, error = _parse_date(attendance_date, "date")
    if error:
        return error
    if selected_date != timezone.localdate():
        return _error(
            "Attendance can only be taken for today.",
            code="invalid_attendance_date",
        )

    session = AttendanceSession.objects.filter(
        section=section,
        date=selected_date,
        taken_by=request.teacher,
    ).first()

    if request.method == "GET":
        records = {
            record.student_id: record
            for record in session.records.all()
        } if session else {}
        students = Student.objects.filter(
            section=section,
            status="ACTIVE",
        ).order_by("roll_number")
        return JsonResponse({
            "section": _section_data(section),
            "date": selected_date.isoformat(),
            "session": _session_data(session) if session else None,
            "students": [
                {
                    **_student_data(student),
                    "attendance": (
                        {
                            "status": records[student.pk].status,
                            "remarks": records[student.pk].remarks or "",
                        }
                        if student.pk in records else None
                    ),
                }
                for student in students
            ],
        })

    payload, error = _read_json(request)
    if error:
        return error
    action = payload.get("action", "draft")
    if not isinstance(action, str) or action not in {"draft", "submit"}:
        return _error("action must be either 'draft' or 'submit'.")
    attendance_rows = payload.get("records")
    if not isinstance(attendance_rows, list):
        return _error("records must be a list of student attendance entries.")

    requested_records = {}
    for row in attendance_rows:
        if not isinstance(row, dict):
            return _error("Each records entry must be a JSON object.")
        student_id = row.get("student_id")
        status = row.get("status")
        remarks = row.get("remarks", "")
        if (
            not isinstance(student_id, int)
            or isinstance(student_id, bool)
            or student_id <= 0
        ):
            return _error("Each record must contain a valid student_id.")
        if student_id in requested_records:
            return _error("Each student may appear only once in records.")
        if not isinstance(status, str) or status not in ATTENDANCE_STATUSES:
            return _error(
                "Each student must have status PRESENT, ABSENT, or LEAVE."
            )
        if remarks is not None and not isinstance(remarks, str):
            return _error("remarks must be a string or null.")
        requested_records[student_id] = {
            "status": status,
            "remarks": remarks or "",
        }

    active_students = list(Student.objects.filter(
        section=section,
        status="ACTIVE",
    ).order_by("roll_number"))
    active_student_ids = {student.pk for student in active_students}
    requested_student_ids = set(requested_records)
    if requested_student_ids != active_student_ids:
        return _error(
            "Attendance must include exactly one valid status for every active student.",
        )

    created = False
    try:
        with transaction.atomic():
            session, created = AttendanceSession.objects.select_for_update().get_or_create(
                section=section,
                date=selected_date,
                taken_by=request.teacher,
                defaults={"status": "DRAFT"},
            )
            if session.status in {"SUBMITTED", "LOCKED"}:
                return _error(
                    "This attendance session is no longer editable.",
                    status=409,
                    code="attendance_not_editable",
                )
            session.taken_by = request.teacher
            session.status = "SUBMITTED" if action == "submit" else "DRAFT"
            session.save(update_fields=["taken_by", "status", "updated_at"])

            existing_records = {
                record.student_id: record
                for record in session.records.select_for_update()
            }
            new_records = []
            updated_records = []
            for student in active_students:
                attendance = requested_records[student.pk]
                record = existing_records.get(student.pk)
                if record is None:
                    new_records.append(AttendanceRecord(
                        session=session,
                        student=student,
                        status=attendance["status"],
                        remarks=attendance["remarks"],
                        marked_by=request.teacher,
                    ))
                else:
                    record.status = attendance["status"]
                    record.remarks = attendance["remarks"]
                    record.marked_by = request.teacher
                    updated_records.append(record)

            if new_records:
                AttendanceRecord.objects.bulk_create(new_records)
            if updated_records:
                AttendanceRecord.objects.bulk_update(
                    updated_records,
                    ["status", "remarks", "marked_by", "updated_at"],
                )
    except IntegrityError:
        return _error(
            "Attendance could not be saved because the session changed. Refresh and try again.",
            status=409,
            code="attendance_conflict",
        )

    session.refresh_from_db()
    return JsonResponse(
        {
            "detail": "Attendance submitted." if action == "submit" else "Draft saved.",
            "session": _session_data(session),
        },
        status=201 if created else 200,
    )


@require_GET
@teacher_api
def attendance_history(request):
    sections_queryset = _teacher_sections(request.teacher)
    sessions = AttendanceSession.objects.filter(
        section__in=sections_queryset,
        taken_by=request.teacher,
    ).select_related(
        "section__class_obj__program",
        "section__class_obj__session",
        "taken_by__user",
    ).annotate(
        student_count=Count("records"),
        present_count=Count("records", filter=Q(records__status="PRESENT")),
        absent_count=Count("records", filter=Q(records__status="ABSENT")),
        leave_count=Count("records", filter=Q(records__status="LEAVE")),
    )

    exact_date = request.GET.get("date")
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")
    parsed_start_date = None
    parsed_end_date = None
    for value, name, lookup in (
        (exact_date, "date", "date"),
        (start_date, "start_date", "date__gte"),
        (end_date, "end_date", "date__lte"),
    ):
        if value:
            parsed_date, error = _parse_date(value, name)
            if error:
                return error
            sessions = sessions.filter(**{lookup: parsed_date})
            if name == "start_date":
                parsed_start_date = parsed_date
            elif name == "end_date":
                parsed_end_date = parsed_date
    if (
        parsed_start_date is not None
        and parsed_end_date is not None
        and parsed_end_date < parsed_start_date
    ):
        return _error("end_date cannot be earlier than start_date.")

    section_id = request.GET.get("section_id")
    if section_id:
        try:
            section_id = int(section_id)
        except ValueError:
            return _error("section_id must be a valid integer.")
        if not sections_queryset.filter(pk=section_id).exists():
            return _error("Section not found.", status=404, code="not_found")
        sessions = sessions.filter(section_id=section_id)

    status = request.GET.get("status")
    if status:
        if status not in SESSION_STATUSES:
            return _error("status must be DRAFT, SUBMITTED, or LOCKED.")
        sessions = sessions.filter(status=status)

    try:
        limit = int(request.GET.get("limit", "50"))
        offset = int(request.GET.get("offset", "0"))
    except ValueError:
        return _error("limit and offset must be integers.")
    if not 1 <= limit <= 100 or offset < 0:
        return _error("limit must be 1-100 and offset cannot be negative.")

    total = sessions.count()
    results = sessions.order_by("-date", "section__name")[offset:offset + limit]
    return JsonResponse({
        "count": total,
        "limit": limit,
        "offset": offset,
        "results": [
            _session_data(
                session,
                {
                    "student_count": session.student_count,
                    "present_count": session.present_count,
                    "absent_count": session.absent_count,
                    "leave_count": session.leave_count,
                },
            )
            for session in results
        ],
    })


@require_GET
@teacher_api
def attendance_session_detail(request, session_id):
    session = AttendanceSession.objects.filter(
        pk=session_id,
        section__in=_teacher_sections(request.teacher),
        taken_by=request.teacher,
    ).select_related(
        "section__class_obj__program",
        "section__class_obj__session",
        "taken_by__user",
    ).first()
    if session is None:
        return _error("Attendance session not found.", status=404, code="not_found")

    records = session.records.select_related("student").order_by(
        "student__roll_number",
    )
    return JsonResponse({
        "session": _session_data(session),
        "records": [
            {
                "student": _student_data(record.student),
                "status": record.status,
                "remarks": record.remarks or "",
            }
            for record in records
        ],
    })
