from django.urls import path

from . import views

app_name = 'mrp'

urlpatterns = [
    path('', views.plan, name='plan'),
    # SKU is last and uses <path:> because Acumatica inventory IDs may contain "/"
    path('breakdown/<path:sku>', views.breakdown, name='breakdown'),
    path('vendor-schedule/', views.vendor_schedule, name='vendor_schedule'),
    path('report/draft/', views.report_draft, name='report_draft'),
    path('report/vendor/<path:vendor_id>', views.vendor_report, name='vendor_report'),
    path('report/search/', views.search_report, name='search_report'),   # before report/<sku>, which would take it
    path('report/<path:sku>', views.report, name='report'),
    path('usage/', views.set_usage, name='set_usage'),
    path('warning-done/', views.warning_done, name='warning_done'),
    path('export.csv', views.export_csv, name='export_csv'),
    path('inventory-history/json/', views.inventory_history_json, name='inventory_history'),
    path('refresh/', views.refresh, name='refresh'),
    path('refresh/status/', views.refresh_status, name='refresh_status'),
]
