from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from ...models import Choice, Poll

DEMO_POLLS = (
    (
        "meetup-topic",
        "What should we cover at the next Python meetup?",
        -1,
        14,
        ("Debugging clinic", "Packaging and releases", "Testing workshop"),
    ),
    (
        "workshop-format",
        "How should we run the spring workshop?",
        2,
        16,
        ("Pair programming", "Guided exercises", "Project demos"),
    ),
    (
        "documentation-day",
        "Which docs should we tackle first?",
        -14,
        -2,
        ("Quickstart", "Examples", "Troubleshooting guide"),
    ),
)


class Command(BaseCommand):
    help = "Create sample polls with open, upcoming, and closed voting windows."

    @transaction.atomic
    def handle(self, *args, **options):
        now = timezone.now()
        created_count = 0
        for slug, question, opens_in, closes_in, choices in DEMO_POLLS:
            poll, created = Poll.objects.get_or_create(
                slug=slug,
                defaults={
                    "question": question,
                    "opens_at": now + timedelta(days=opens_in),
                    "closes_at": now + timedelta(days=closes_in),
                },
            )
            if created:
                Choice.objects.bulk_create([Choice(poll=poll, text=text) for text in choices])
                created_count += 1
        self.stdout.write(self.style.SUCCESS(f"Created {created_count} sample poll(s)."))
