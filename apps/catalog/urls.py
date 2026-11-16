from django.urls import path

from . import views

urlpatterns = [
    path("catalog/", views.catalog_index, name="catalog"),
    path("catalog/category/new/", views.category_create, name="category_create"),
    path("catalog/category/<int:pk>/", views.catalog_category, name="catalog_category"),
    path("catalog/category/<int:pk>/edit/", views.category_edit, name="category_edit"),
    path("catalog/category/<int:pk>/archive/", views.category_archive, name="category_archive"),
    path("catalog/category/<int:pk>/restore/", views.category_restore, name="category_restore"),
    path("catalog/item/new/", views.item_create, name="item_create"),
    path("catalog/item/pick/", views.item_pick, name="item_pick"),
    path("catalog/item/<int:pk>/", views.item_detail, name="item_detail"),
    path("catalog/item/<int:pk>/edit/", views.item_edit, name="item_edit"),
    path("catalog/item/<int:pk>/move/", views.item_move, name="item_move"),
    path("catalog/item/<int:pk>/archive/", views.item_archive, name="item_archive"),
    path("catalog/item/<int:pk>/restore/", views.item_restore, name="item_restore"),
    # Последним: /catalog/boards/ и т. п.
    path("catalog/<slug:section>/", views.catalog_section, name="catalog_section"),
]
