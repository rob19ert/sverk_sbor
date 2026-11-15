from django.urls import path

from . import views

urlpatterns = [
    path("staff/", views.staff_list, name="staff_list"),
    path("staff/invite/", views.staff_invite, name="staff_invite"),
    path("staff/link/", views.staff_link, name="staff_link"),
    path("staff/invitations/<int:pk>/cancel/", views.invitation_cancel, name="invitation_cancel"),
    path("staff/<int:pk>/roles/", views.user_roles, name="user_roles"),
    path("staff/<int:pk>/reset-link/", views.user_reset_link, name="user_reset_link"),
    path("staff/<int:pk>/block/", views.user_block, name="user_block"),
    path("staff/<int:pk>/unblock/", views.user_unblock, name="user_unblock"),
    # Открываются без входа — по одноразовой ссылке.
    path("invite/<str:token>/", views.invite_accept, name="invite_accept"),
    path("reset/<str:token>/", views.reset_password, name="reset_password"),
]
