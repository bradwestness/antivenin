from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.timezone import now as current_time
from django.views.decorators.http import require_POST, require_safe

from .forms import BallotForm
from .models import Poll
from .voting import VoteOutcome, cast_ballot, has_voted, poll_status, voting_allowed


@require_safe
def index(request):
    now = current_time()
    entries = [{"poll": poll, "status": poll_status(poll, at=now)} for poll in Poll.objects.all()]
    return render(request, "polls/index.html", {"entries": entries})


def show_poll(request, poll, form, *, status=200):
    now = current_time()
    voted = request.user.is_authenticated and has_voted(poll, voter_id=request.user.pk)
    context = {
        "poll": poll,
        "form": form,
        "status": poll_status(poll, at=now),
        "voted": voted,
        "can_vote": voting_allowed(poll, at=now, already_voted=voted),
    }
    return render(request, "polls/detail.html", context, status=status)


@require_safe
def detail(request, slug):
    poll = get_object_or_404(Poll, slug=slug)
    return show_poll(request, poll, BallotForm(poll))


@require_POST
def vote(request, slug):
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("polls:detail", kwargs={"slug": slug}))
    poll = get_object_or_404(Poll, slug=slug)
    form = BallotForm(poll, request.POST)
    if not form.is_valid():
        return show_poll(request, poll, form, status=400)

    outcome = cast_ballot(
        poll, form.cleaned_data["choice"], voter_id=request.user.pk, at=current_time()
    )
    if outcome is VoteOutcome.OUTSIDE_WINDOW:
        messages.error(request, "This poll is outside its voting window.")
        return redirect("polls:detail", slug=slug)
    if outcome is VoteOutcome.ALREADY_VOTED:
        messages.info(request, "You already voted in this poll.")
    else:
        messages.success(request, "Your vote was recorded.")
    return redirect("polls:results", slug=slug)


@require_safe
def results(request, slug):
    poll = get_object_or_404(Poll, slug=slug)
    choices = list(poll.choices.annotate(vote_count=Count("ballots")))
    total = sum(choice.vote_count for choice in choices)
    context = {"poll": poll, "choices": choices, "total": total}
    return render(request, "polls/results.html", context)
