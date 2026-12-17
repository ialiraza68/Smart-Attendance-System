from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    AcademicClass, AcademicSession, AttendanceRecord, AttendanceSession,
    ClassSubject, Program, Section, Student, Subject, Teacher,
    TeachingAssignment,
)


class LoginCsrfTests(TestCase):
    def test_login_form_submits_with_valid_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        response = client.get(reverse("login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        csrf_cookie = client.cookies.get("csrftoken")
        self.assertIsNotNone(csrf_cookie)

        response = client.post(
            reverse("login"),
            {
                "username": "missing-user",
                "password": "invalid-password",
                "csrfmiddlewaretoken": csrf_cookie.value,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid username or password.")


class AttendanceWorkflowTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.teacher_user = user_model.objects.create_user(
            username="teacher", password="password123", role="TEACHER"
        )
        self.other_user = user_model.objects.create_user(
            username="other", password="password123", role="TEACHER"
        )
        self.teacher = Teacher.objects.create(
            user=self.teacher_user, employee_id="T-001"
        )
        self.other_teacher = Teacher.objects.create(
            user=self.other_user, employee_id="T-002"
        )
        academic_session = AcademicSession.objects.create(
            name="2026-27", start_date=date(2026, 8, 1), end_date=date(2027, 6, 30)
        )
        program = Program.objects.create(name="Computer Science")
        academic_class = AcademicClass.objects.create(
            session=academic_session, program=program, year="1ST"
        )
        self.section = Section.objects.create(class_obj=academic_class, name="A")
        self.other_section = Section.objects.create(class_obj=academic_class, name="B")
        subject = Subject.objects.create(name="Math", code="MATH-1")
        class_subject = ClassSubject.objects.create(
            academic_class=academic_class, subject=subject
        )
        TeachingAssignment.objects.create(
            teacher=self.teacher, class_subject=class_subject, section=self.section
        )
        TeachingAssignment.objects.create(
            teacher=self.other_teacher,
            class_subject=class_subject,
            section=self.other_section,
        )
        other_subject = Subject.objects.create(name="Science", code="SCI-1")
        other_class_subject = ClassSubject.objects.create(
            academic_class=academic_class,
            subject=other_subject,
        )
        TeachingAssignment.objects.create(
            teacher=self.other_teacher,
            class_subject=other_class_subject,
            section=self.section,
        )
        self.students = [
            Student.objects.create(
                roll_number=f"R-{index}", name=f"Student {index}",
                father_name="Parent", gender="MALE", parent_phone="000",
                section=self.section, admission_date=date(2026, 8, 1),
            )
            for index in range(1, 3)
        ]

    def login_teacher(self, user=None):
        self.client.force_login(user or self.teacher_user)

    def test_teacher_can_submit_complete_roster_once(self):
        self.login_teacher()
        response = self.client.post(
            reverse("attendance_take_section", args=[self.section.pk]),
            {
                "date": timezone.localdate().isoformat(),
                "action": "submit",
                **{
                    f"status_{student.pk}": "PRESENT"
                    for student in self.students
                },
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AttendanceSession.objects.count(), 1)
        self.assertEqual(AttendanceRecord.objects.count(), 2)

        response = self.client.post(
            reverse("attendance_take_section", args=[self.section.pk]),
            {
                "date": timezone.localdate().isoformat(),
                "action": "submit",
                **{
                    f"status_{student.pk}": "ABSENT"
                    for student in self.students
                },
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AttendanceSession.objects.count(), 1)
        self.assertEqual(AttendanceRecord.objects.filter(status="ABSENT").count(), 0)

    def test_teacher_can_save_mixed_attendance_statuses(self):
        self.login_teacher()
        statuses = ["PRESENT", "LEAVE"]
        response = self.client.post(
            reverse("attendance_take_section", args=[self.section.pk]),
            {
                "date": timezone.localdate().isoformat(),
                "action": "submit",
                **{
                    f"status_{student.pk}": status
                    for student, status in zip(self.students, statuses)
                },
            },
        )

        self.assertEqual(response.status_code, 302)
        records = AttendanceRecord.objects.order_by("student_id")
        self.assertEqual(list(records.values_list("status", flat=True)), statuses)

    def test_selecting_section_loads_student_roster(self):
        self.login_teacher()
        response = self.client.get(
            reverse("attendance_take"),
            {"section_id": self.section.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.students[0].name)
        self.assertContains(response, self.students[1].name)

    def test_teacher_cannot_access_unassigned_section(self):
        self.login_teacher()
        response = self.client.get(
            reverse("attendance_take_section", args=[self.other_section.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_incomplete_submission_does_not_create_session(self):
        self.login_teacher()
        response = self.client.post(
            reverse("attendance_take_section", args=[self.section.pk]),
            {
                "date": timezone.localdate().isoformat(),
                "action": "submit",
                f"status_{self.students[0].pk}": "PRESENT",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AttendanceSession.objects.exists())

    def test_future_date_is_rejected(self):
        self.login_teacher()
        future = timezone.localdate() + timedelta(days=1)
        response = self.client.post(
            reverse("attendance_take_section", args=[self.section.pk]),
            {
                "date": future.isoformat(),
                "action": "submit",
                **{
                    f"status_{student.pk}": "PRESENT"
                    for student in self.students
                },
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AttendanceSession.objects.exists())

    def test_past_date_is_rejected_for_attendance_taking(self):
        self.login_teacher()
        past = timezone.localdate() - timedelta(days=1)
        response = self.client.post(
            reverse("attendance_take_section", args=[self.section.pk]),
            {
                "date": past.isoformat(),
                "action": "submit",
                **{
                    f"status_{student.pk}": "PRESENT"
                    for student in self.students
                },
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(AttendanceSession.objects.exists())

    def test_same_teacher_updates_their_own_draft(self):
        self.login_teacher()
        url = reverse("attendance_take_section", args=[self.section.pk])
        first_statuses = ["PRESENT", "ABSENT"]
        response = self.client.post(
            url,
            {
                "date": timezone.localdate().isoformat(),
                "action": "draft",
                **{
                    f"status_{student.pk}": status
                    for student, status in zip(self.students, first_statuses)
                },
            },
        )
        self.assertEqual(response.status_code, 302)
        session = AttendanceSession.objects.get(
            section=self.section,
            date=timezone.localdate(),
            taken_by=self.teacher,
        )

        second_statuses = ["LEAVE", "PRESENT"]
        response = self.client.post(
            url,
            {
                "date": timezone.localdate().isoformat(),
                "action": "draft",
                **{
                    f"status_{student.pk}": status
                    for student, status in zip(self.students, second_statuses)
                },
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(AttendanceSession.objects.count(), 1)
        self.assertEqual(
            AttendanceSession.objects.get().pk,
            session.pk,
        )
        self.assertEqual(
            list(session.records.order_by("student_id").values_list("status", flat=True)),
            second_statuses,
        )

    def test_teachers_submit_separate_sessions_for_same_section_and_date(self):
        today = timezone.localdate()
        url = reverse("attendance_take_section", args=[self.section.pk])

        self.login_teacher(self.teacher_user)
        response = self.client.post(url, {
            "date": today.isoformat(),
            "action": "submit",
            **{f"status_{student.pk}": "PRESENT" for student in self.students},
        })
        self.assertEqual(response.status_code, 302)
        first_session = AttendanceSession.objects.get(taken_by=self.teacher)

        self.login_teacher(self.other_user)
        response = self.client.post(url, {
            "date": today.isoformat(),
            "action": "submit",
            **{f"status_{student.pk}": "ABSENT" for student in self.students},
        })
        self.assertEqual(response.status_code, 302)
        second_session = AttendanceSession.objects.get(taken_by=self.other_teacher)

        self.assertNotEqual(first_session.pk, second_session.pk)
        self.assertEqual(AttendanceSession.objects.filter(
            section=self.section,
            date=today,
        ).count(), 2)
        self.assertEqual(
            set(first_session.records.values_list("status", flat=True)),
            {"PRESENT"},
        )
        self.assertEqual(
            set(second_session.records.values_list("status", flat=True)),
            {"ABSENT"},
        )

        history = self.client.get(reverse("attendance_history"))
        self.assertEqual(history.context["sessions"].count(), 1)
        self.assertEqual(
            history.context["sessions"].get().pk,
            second_session.pk,
        )
        self.assertEqual(
            self.client.get(
                reverse("attendance_session_detail", args=[first_session.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("attendance_session_detail", args=[second_session.pk])
            ).status_code,
            200,
        )

        self.client.force_login(self.teacher_user)
        dashboard = self.client.get(reverse("attendance_dashboard"))
        self.assertEqual(dashboard.context["today_sessions"].count(), 1)
        self.assertEqual(
            dashboard.context["today_sessions"].get().pk,
            first_session.pk,
        )

        admin_user = get_user_model().objects.create_user(
            username="admin",
            password="password123",
            role="ADMIN",
        )
        self.client.force_login(admin_user)
        admin_dashboard = self.client.get(reverse("admin_attendance_dashboard"))
        self.assertEqual(admin_dashboard.context["today_sessions"].count(), 2)
        self.assertEqual(
            self.client.get(
                reverse("attendance_session_detail", args=[second_session.pk])
            ).status_code,
            200,
        )
        self.client.post(reverse("attendance_lock", args=[second_session.pk]))
        second_session.refresh_from_db()
        self.assertEqual(second_session.status, "LOCKED")
        self.client.post(reverse("attendance_reopen", args=[second_session.pk]))
        second_session.refresh_from_db()
        self.assertEqual(second_session.status, "DRAFT")

    def test_locked_session_rejects_teacher_updates(self):
        self.login_teacher()
        response = self.client.post(
            reverse("attendance_take_section", args=[self.section.pk]),
            {
                "date": timezone.localdate().isoformat(),
                "action": "draft",
                **{
                    f"status_{student.pk}": "PRESENT"
                    for student in self.students
                },
            },
        )
        self.assertEqual(response.status_code, 302)
        attendance_session = AttendanceSession.objects.get(taken_by=self.teacher)
        attendance_session.status = "LOCKED"
        attendance_session.save(update_fields=["status"])

        response = self.client.post(
            reverse("attendance_take_section", args=[self.section.pk]),
            {
                "date": timezone.localdate().isoformat(),
                "action": "draft",
                **{
                    f"status_{student.pk}": "ABSENT"
                    for student in self.students
                },
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(attendance_session.records.filter(status="PRESENT").count(), 2)
        self.assertEqual(attendance_session.status, "LOCKED")

    def test_history_can_filter_past_sessions(self):
        past = timezone.localdate() - timedelta(days=1)
        past_session = AttendanceSession.objects.create(
            section=self.section,
            date=past,
            taken_by=self.teacher,
            status="SUBMITTED",
        )
        AttendanceRecord.objects.create(
            session=past_session,
            student=self.students[0],
            status="PRESENT",
            marked_by=self.teacher,
        )
        self.login_teacher()

        response = self.client.get(
            reverse("attendance_history"),
            {"date": past.isoformat()},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["sessions"].count(), 1)
        self.assertEqual(response.context["sessions"].get().pk, past_session.pk)
