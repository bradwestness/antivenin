from django.contrib import admin

from .models import Choice, Poll


class ChoiceInline(admin.TabularInline):
    model = Choice
    extra = 3


@admin.register(Poll)
class PollAdmin(admin.ModelAdmin):
    list_display = ("question", "opens_at", "closes_at")
    prepopulated_fields = {"slug": ("question",)}
    inlines = [ChoiceInline]
