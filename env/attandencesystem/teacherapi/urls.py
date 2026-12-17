from django.urls import path

from . import views


urlpatterns = [
    path("auth/csrf/", views.csrf_token, name="teacherapi_csrf"),
    path("auth/login/", views.login_api, name="teacherapi_login"),
    path("auth/logout/", views.logout_api, name="teacherapi_logout"),
    path("auth/me/", views.current_user, name="teacherapi_current_user"),
    path("dashboard/", views.dashboard, name="teacherapi_dashboard"),
    path("assignments/", views.assignments, name="teacherapi_assignments"),
    path("sections/", views.sections, name="teacherapi_sections"),
    path(
        "sections/<int:section_id>/students/",
        views.section_students,
        name="teacherapi_section_students",
    ),
    path(
        "sections/<int:section_id>/attendance/<str:attendance_date>/",
        views.section_attendance,
        name="teacherapi_section_attendance",
    ),
    path(
        "attendance/sessions/",
        views.attendance_history,
        name="teacherapi_attendance_history",
    ),
    path(
        "attendance/sessions/<int:session_id>/",
        views.attendance_session_detail,
        name="teacherapi_attendance_session_detail",
    ),
]