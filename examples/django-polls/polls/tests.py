from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import StringIO
from threading import Barrier, Event, local
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, connections, transaction
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse

from . import voting
from .models import Ballot, Choice, Poll

OPEN = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
CLOSE = OPEN + timedelta(hours=1)
TICK = timedelta(microseconds=1)


class TimestampTests(SimpleTestCase):
    def test_timestamp_conversion_preserves_microseconds_and_time_zones(self):
        before_epoch = voting.EPOCH - TICK
        other_zone = timezone(timedelta(hours=5, minutes=30))
        self.assertEqual(voting.to_ticks(before_epoch), -1)
        self.assertEqual(voting.to_ticks(OPEN + TICK) - voting.to_ticks(OPEN), 1)
        self.assertEqual(voting.to_ticks(OPEN.astimezone(other_zone)), voting.to_ticks(OPEN))


class PolicyBoundaryTests(SimpleTestCase):
    def test_unordered_window_never_reaches_the_verified_policy(self):
        poll = Poll(opens_at=CLOSE, closes_at=OPEN)
        with patch.object(voting, "can_cast_ballot") as policy:
            with self.assertRaisesRegex(ValueError, "opening.*closing"):
                voting.voting_allowed(poll, at=OPEN)
            policy.assert_not_called()

    def test_integer_vote_flag_never_reaches_the_verified_policy(self):
        poll = Poll(opens_at=OPEN, closes_at=CLOSE)
        with patch.object(voting, "can_cast_ballot") as policy:
            with self.assertRaisesRegex(TypeError, "already_voted"):
                voting.voting_allowed(poll, at=OPEN, already_voted=1)
            policy.assert_not_called()

    def test_naive_time_has_a_boundary_error(self):
        poll = Poll(opens_at=OPEN, closes_at=CLOSE)
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            voting.voting_allowed(poll, at=OPEN.replace(tzinfo=None))


class PollTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.voter = get_user_model().objects.create_user(
            username="reader", password="test-password"
        )
        cls.poll = Poll.objects.create(
            slug="meetup-topic", question="What should we discuss?", opens_at=OPEN, closes_at=CLOSE
        )
        cls.first = Choice.objects.create(poll=cls.poll, text="Packaging")
        cls.second = Choice.objects.create(poll=cls.poll, text="Testing")

    def setUp(self):
        urls = {"slug": self.poll.slug}
        self.detail_url = reverse("polls:detail", kwargs=urls)
        self.vote_url = reverse("polls:vote", kwargs=urls)
        self.results_url = reverse("polls:results", kwargs=urls)

    def post_vote(self, at, choice):
        with patch("polls.views.current_time", return_value=at):
            return self.client.post(self.vote_url, {"choice": choice.pk})

    def test_public_list_and_detail_show_open_poll(self):
        with patch("polls.views.current_time", return_value=OPEN):
            self.assertContains(self.client.get(reverse("polls:index")), self.poll.question)
            detail = self.client.get(self.detail_url)
        self.assertContains(detail, "Sign in to vote")
        self.assertContains(detail, 'data-status="Open"')

    def test_anonymous_vote_requires_sign_in(self):
        response = self.post_vote(OPEN, self.first)
        self.assertRedirects(response, f"{reverse('login')}?next={self.detail_url}")
        self.assertFalse(Ballot.objects.exists())

    def test_vote_requires_post_and_csrf(self):
        self.client.force_login(self.voter)
        self.assertEqual(self.client.get(self.vote_url).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.voter)
        self.assertEqual(
            csrf_client.post(self.vote_url, {"choice": self.first.pk}).status_code, 403
        )
        with patch("polls.views.current_time", return_value=OPEN):
            detail = csrf_client.get(self.detail_url)
            self.assertContains(detail, "Cast vote")
            token = csrf_client.cookies["csrftoken"].value
            response = csrf_client.post(
                self.vote_url, {"choice": self.first.pk, "csrfmiddlewaretoken": token}
            )
        self.assertRedirects(response, self.results_url)
        self.assertEqual(Ballot.objects.count(), 1)

    def test_opening_instant_is_included_and_closing_instant_is_excluded(self):
        self.client.force_login(self.voter)
        for at in [OPEN - TICK, CLOSE, CLOSE + TICK]:
            with self.subTest(at=at):
                self.assertRedirects(self.post_vote(at, self.first), self.detail_url)
                self.assertFalse(Ballot.objects.exists())
        self.assertRedirects(self.post_vote(OPEN, self.first), self.results_url)
        self.assertEqual(Ballot.objects.get().choice, self.first)

    def test_repeat_vote_preserves_first_choice(self):
        self.client.force_login(self.voter)
        self.assertRedirects(self.post_vote(OPEN, self.first), self.results_url)
        self.assertRedirects(self.post_vote(CLOSE - TICK, self.second), self.results_url)
        self.assertEqual(Ballot.objects.get().choice, self.first)
        self.assertContains(self.client.get(self.results_url), "1 ballot cast")

    def test_accepts_distinct_voters_for_same_poll(self):
        another = get_user_model().objects.create_user(username="neighbor")
        first = voting.cast_ballot(self.poll, self.first, voter_id=self.voter.pk, at=OPEN)
        second = voting.cast_ballot(self.poll, self.second, voter_id=another.pk, at=OPEN)
        self.assertEqual([first, second], [voting.VoteOutcome.RECORDED] * 2)
        self.assertEqual(Ballot.objects.filter(poll=self.poll).count(), 2)

    def test_choice_from_another_poll_is_rejected(self):
        other = Poll.objects.create(slug="other", question="Other?", opens_at=OPEN, closes_at=CLOSE)
        foreign = Choice.objects.create(poll=other, text="Other option")
        self.client.force_login(self.voter)
        response = self.post_vote(OPEN, foreign)
        self.assertContains(response, "Select a valid choice", status_code=400)
        self.assertFalse(Ballot.objects.exists())

    def test_database_rejects_unordered_window(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Poll.objects.create(slug="bad", question="Invalid?", opens_at=CLOSE, closes_at=OPEN)

    def test_database_rejects_a_duplicate_without_application_checks(self):
        Ballot.objects.create(poll=self.poll, choice=self.first, voter=self.voter)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Ballot.objects.create(poll=self.poll, choice=self.second, voter=self.voter)

    def test_seed_command_is_repeatable(self):
        stdout = StringIO()
        call_command("seed_polls", stdout=stdout)
        new_choice_count = Choice.objects.count()
        call_command("seed_polls", stdout=stdout)
        self.assertIn("Created 0 sample poll(s).", stdout.getvalue())
        self.assertEqual(Choice.objects.count(), new_choice_count)


class VoteRaceTests(TransactionTestCase):
    def test_stale_eligibility_checks_still_produce_one_ballot(self):
        poll = Poll.objects.create(
            slug="race", question="Which option?", opens_at=OPEN, closes_at=CLOSE
        )
        voter = get_user_model().objects.create_user(username="voter")
        winner = Choice.objects.create(poll=poll, text="First choice")
        contender = Choice.objects.create(poll=poll, text="Second choice")

        both_read = Barrier(2, timeout=10)
        first_committed = Event()
        thread_state = local()
        read_ballot = voting.has_voted

        def overlap_admission_checks(poll, *, voter_id):
            voted = read_ballot(poll, voter_id=voter_id)
            if not voted:
                both_read.wait()
                if not thread_state.first and not first_committed.wait(timeout=10):
                    raise TimeoutError("First ballot did not finish.")
            return voted

        def submit(choice, *, first):
            thread_state.first = first
            try:
                return voting.cast_ballot(poll, choice, voter_id=voter.pk, at=OPEN)
            finally:
                if first:
                    first_committed.set()
                connections.close_all()

        with (
            patch.object(voting, "has_voted", side_effect=overlap_admission_checks),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(submit, winner, first=True)
            second = pool.submit(submit, contender, first=False)
            self.assertEqual(first.result(timeout=15), voting.VoteOutcome.RECORDED)
            self.assertEqual(second.result(timeout=15), voting.VoteOutcome.ALREADY_VOTED)
        self.assertEqual(Ballot.objects.get().choice, winner)
