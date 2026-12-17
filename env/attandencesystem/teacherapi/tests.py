import json
from datetime import timedelta

from django.test import Client, TestCase
from django.utils import timezone

from academics.models import (
    AcademicClass,
    AcademicSession,
    AttendanceRecord,
    AttendanceSession,
    ClassSubject,
    Program,
    Section,
    Student,
    Subject,
    Teacher,
    TeachingAssignment,
)
from user.models import User


class TeacherApiAttendanceTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.user = User.objects.create_user(
            username="teacher1",
            password="secure-password",
            role="TEACHER",
            first_name="Taylor",
            last_name="Teacher",
        )
        self.teacher = Teacher.objects.create(
            user=self.user,
            employee_id="T-001",
        )
        self.other_user = User.objects.create_user(
            username="teacher2",
            password="secure-password",
            role="TEACHER",
            first_name="Morgan",
            last_name="Teacher",
        )
        self.other_teacher = Teacher.objects.create(
            user=self.other_user,
            employee_id="T-002",
        )
        session = AcademicSession.objects.create(
            name="2026-2027",
            start_date="2026-08-01",
            end_date="2027-07-31",
            is_active=True,
        )
        program = Program.objects.create(name="Computer Science")
        academic_class = AcademicClass.objects.create(
            session=session,
            program=program,
            year="1ST",
        )
        self.section = Section.objects.create(
            class_obj=academic_class,
            name="A",
        )
        subject = Subject.objects.create(
            name="Programming",
            code="CS101",
        )
        class_subject = ClassSubject.objects.create(
            academic_class=academic_class,
            subject=subject,
        )
        TeachingAssignment.objects.create(
            teacher=self.teacher,
            class_subject=class_subject,
            section=self.section,
        )
        other_subject = Subject.objects.create(
            name="Algorithms",
            code="CS102",
        )
        other_class_subject = ClassSubject.objects.create(
            academic_class=academic_class,
            subject=other_subject,
        )
        TeachingAssignment.objects.create(
            teacher=self.other_teacher,
            class_subject=other_class_subject,
            section=self.section,
        )
        self.student = Student.objects.create(
            roll_number="CS-001",
            name="Alex Student",
            father_name="Jordan Student",
            gender="MALE",
            parent_phone="5550001",
            section=self.section,
            admission_date="2026-08-01",
        )

    def _login(self, client=None, username="teacher1"):
        client = client or self.client
        csrf_response = client.get("/api/auth/csrf/")
        csrf_token = csrf_response.json()["csrf_token"]
        response = client.post(
            "/api/auth/login/",
            data=json.dumps({
                "username": username,
                "password": "secure-password",
            }),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(response.status_code, 200)
        return response.json()["csrf_token"]

    def test_api_requires_teacher_login(self):
        response = self.client.get("/api/sections/")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "authentication_required")

    def test_login_and_attendance_draft_submit_flow(self):
        csrf_token = self._login()
        attendance_url = (
            f"/api/sections/{self.section.pk}/attendance/"
            f"{timezone.localdate().isoformat()}/"
        )
        headers = {"HTTP_X_CSRFTOKEN": csrf_token}

        empty_response = self.client.get(attendance_url)
        self.assertEqual(empty_response.status_code, 200)
        self.assertIsNone(empty_response.json()["session"])

        invalid_response = self.client.post(
            attendance_url,
            data=json.dumps({"action": "draft", "records": []}),
            content_type="application/json",
            **headers,
        )
        self.assertEqual(invalid_response.status_code, 400)

        draft_response = self.client.post(
            attendance_url,
            data=json.dumps({
                "action": "draft",
                "records": [{
                    "student_id": self.student.pk,
                    "status": "PRESENT",
                    "remarks": "",
                }],
            }),
            content_type="application/json",
            **headers,
        )
        self.assertEqual(draft_response.status_code, 201)
        self.assertEqual(draft_response.json()["session"]["status"], "DRAFT")
        draft_session_id = draft_response.json()["session"]["id"]

        updated_draft_response = self.client.post(
            attendance_url,
            data=json.dumps({
                "action": "draft",
                "records": [{
                    "student_id": self.student.pk,
                    "status": "LEAVE",
                    "remarks": "Updated draft",
                }],
            }),
            content_type="application/json",
            **headers,
        )
        self.assertEqual(updated_draft_response.status_code, 200)
        self.assertEqual(
            updated_draft_response.json()["session"]["id"],
            draft_session_id,
        )

        submit_response = self.client.post(
            attendance_url,
            data=json.dumps({
                "action": "submit",
                "records": [{
                    "student_id": self.student.pk,
                    "status": "ABSENT",
                }],
            }),
            content_type="application/json",
            **headers,
        )
        self.assertEqual(submit_response.status_code, 200)
        self.assertEqual(submit_response.json()["session"]["status"], "SUBMITTED")

        locked_response = self.client.post(
            attendance_url,
            data=json.dumps({
                "action": "draft",
                "records": [{
                    "student_id": self.student.pk,
                    "status": "PRESENT",
                }],
            }),
            content_type="application/json",
            **headers,
        )
        self.assertEqual(locked_response.status_code, 409)

        AttendanceSession.objects.filter(pk=draft_session_id).update(status="LOCKED")
        locked_response = self.client.post(
            attendance_url,
            data=json.dumps({
                "action": "draft",
                "records": [{
                    "student_id": self.student.pk,
                    "status": "PRESENT",
                }],
            }),
            content_type="application/json",
            **headers,
        )
        self.assertEqual(locked_response.status_code, 409)

    def test_teacher_cannot_read_unassigned_section(self):
        other_section = Section.objects.create(
            class_obj=self.section.class_obj,
            name="B",
        )
        self._login()

        response = self.client.get(
            f"/api/sections/{other_section.pk}/students/"
        )

        self.assertEqual(response.status_code, 404)
        attendance_response = self.client.get(
            f"/api/sections/{other_section.pk}/attendance/"
            f"{timezone.localdate().isoformat()}/"
        )
        self.assertEqual(attendance_response.status_code, 404)

    def test_teachers_have_isolated_sessions_history_and_details(self):
        today = timezone.localdate()
        attendance_url = (
            f"/api/sections/{self.section.pk}/attendance/{today.isoformat()}/"
        )

        first_csrf = self._login()
        first_response = self.client.post(
            attendance_url,
            data=json.dumps({
                "action": "submit",
                "records": [{
                    "student_id": self.student.pk,
                    "status": "PRESENT",
                }],
            }),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=first_csrf,
        )
        self.assertEqual(first_response.status_code, 201)
        first_session_id = first_response.json()["session"]["id"]

        other_client = Client(enforce_csrf_checks=True)
        other_csrf = self._login(other_client, username="teacher2")
        second_response = other_client.post(
            attendance_url,
            data=json.dumps({
                "action": "submit",
                "records": [{
                    "student_id": self.student.pk,
                    "status": "ABSENT",
                }],
            }),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=other_csrf,
        )
        self.assertEqual(second_response.status_code, 201)
        second_session_id = second_response.json()["session"]["id"]
        self.assertNotEqual(first_session_id, second_session_id)

        first_attendance = self.client.get(attendance_url).json()
        second_attendance = other_client.get(attendance_url).json()
        self.assertEqual(first_attendance["session"]["id"], first_session_id)
        self.assertEqual(
            first_attendance["students"][0]["attendance"]["status"],
            "PRESENT",
        )
        self.assertEqual(second_attendance["session"]["id"], second_session_id)
        self.assertEqual(
            second_attendance["students"][0]["attendance"]["status"],
            "ABSENT",
        )

        first_history = self.client.get("/api/attendance/sessions/").json()
        second_history = other_client.get("/api/attendance/sessions/").json()
        self.assertEqual([row["id"] for row in first_history["results"]], [first_session_id])
        self.assertEqual([row["id"] for row in second_history["results"]], [second_session_id])
        self.assertEqual(
            self.client.get(
                f"/api/attendance/sessions/{second_session_id}/"
            ).status_code,
            404,
        )
        self.assertEqual(
            other_client.get(
                f"/api/attendance/sessions/{first_session_id}/"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get("/api/dashboard/").json()["summary"]["session_count"],
            1,
        )
        self.assertEqual(
            other_client.get("/api/dashboard/").json()["summary"]["session_count"],
            1,
        )

    def test_attendance_api_rejects_past_and_future_dates_but_history_allows_past(self):
        csrf_token = self._login()
        today = timezone.localdate()
        for selected_date in (
            today - timedelta(days=1),
            today + timedelta(days=1),
        ):
            url = (
                f"/api/sections/{self.section.pk}/attendance/"
                f"{selected_date.isoformat()}/"
            )
            get_response = self.client.get(url)
            self.assertEqual(get_response.status_code, 400)
            post_response = self.client.post(
                url,
                data=json.dumps({"action": "draft", "records": []}),
                content_type="application/json",
                HTTP_X_CSRFTOKEN=csrf_token,
            )
            self.assertEqual(post_response.status_code, 400)

        past_date = today - timedelta(days=1)
        past_session = AttendanceSession.objects.create(
            section=self.section,
            date=past_date,
            taken_by=self.teacher,
            status="SUBMITTED",
        )
        AttendanceRecord.objects.create(
            session=past_session,
            student=self.student,
            status="PRESENT",
            marked_by=self.teacher,
        )
        history_response = self.client.get(
            "/api/attendance/sessions/",
            {"date": past_date.isoformat()},
        )

        self.assertEqual(history_response.status_code, 200)
        self.assertEqual(
            [row["id"] for row in history_response.json()["results"]],
            [past_session.pk],
        )
