import json

from django.test import Client, TestCase
from django.utils import timezone

from academics.models import (
    AcademicClass,
    AcademicSession,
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
        self.student = Student.objects.create(
            roll_number="CS-001",
            name="Alex Student",
            father_name="Jordan Student",
            gender="MALE",
            parent_phone="5550001",
            section=self.section,
            admission_date="2026-08-01",
        )

    def _login(self):
        csrf_response = self.client.get("/api/auth/csrf/")
        csrf_token = csrf_response.json()["csrf_token"]
        response = self.client.post(
            "/api/auth/login/",
            data=json.dumps({
                "username": "teacher1",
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
