from django.urls import path

from . import views

urlpatterns = [
    path("warehouse/", views.warehouse, name="warehouse"),
    path("warehouse/journal/", views.journal, name="stock_journal"),
    path("warehouse/locations/", views.locations, name="stock_locations"),
    path("warehouse/locations/add/", views.location_add, name="location_add"),
    path("warehouse/locations/<int:pk>/rename/", views.location_rename, name="location_rename"),
    path("warehouse/locations/<int:pk>/archive/", views.location_archive, {"archived": True}, name="location_archive"),
    path("warehouse/locations/<int:pk>/restore/", views.location_archive, {"archived": False}, name="location_restore"),
    path("warehouse/receive/", views.receive, name="stock_receive"),
    path("warehouse/receive/pick/", views.item_pick, name="stock_item_pick"),
    path("warehouse/labels/", views.labels, name="stock_labels"),
    path("scan/", views.scan, name="scan"),
    path("warehouse/confirm/", views.confirmations, name="stock_confirmations"),
    path("warehouse/confirm/action/", views.confirmations_action, name="stock_confirmations_action"),
    path("warehouse/op/<int:pk>/", views.op_done, name="stock_op_done"),
    path("warehouse/op/<int:pk>/return/", views.op_return, name="stock_op_return"),
    path("warehouse/discrepancies/", views.discrepancies, name="stock_discrepancies"),
    path("warehouse/discrepancies/<int:pk>/fix/", views.discrepancy_fix, name="stock_discrepancy_fix"),
    path("warehouse/discrepancies/<int:pk>/close/", views.discrepancy_close, name="stock_discrepancy_close"),
    # Короткий адрес коробки — он зашит в QR-код: <PORTAL_URL>/b/<код>
    path("b/<str:code>", views.box_detail, name="box_detail"),
    path("b/<str:code>/issue/", views.box_issue, name="box_issue"),
    path("b/<str:code>/discrepancy/", views.box_discrepancy, name="box_discrepancy"),
    path("b/<str:code>/refill/", views.box_refill, name="box_refill"),
    path("b/<str:code>/move/", views.box_move, name="box_move"),
    path("b/<str:code>/adjust/", views.box_adjust, name="box_adjust"),
    path("b/<str:code>/writeoff/", views.box_writeoff, name="box_writeoff"),
    path("b/<str:code>/archive/", views.box_archive, {"archived": True}, name="box_archive"),
    path("b/<str:code>/restore/", views.box_archive, {"archived": False}, name="box_restore"),
]
