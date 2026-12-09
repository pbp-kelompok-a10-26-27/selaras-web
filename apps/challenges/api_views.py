from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.formats import date_format
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .models import (
    Challenge,
    ChallengeParticipation,
    ChallengeProgress,
    ChallengeTodo,
    UserBadge,
)
from .serializers import (
    BadgeSerializer,
    ChallengeListSerializer,
    ChallengeParticipationSerializer,
    ChallengeProgressRecordSerializer,
    ChallengeProgressSummarySerializer,
    CheckInInputSerializer,
    CommunityGoalProgressSerializer,
    FeaturedBadgeInputSerializer,
    LeaderboardEntrySerializer,
    UserBadgeSerializer,
)
from .weather import get_current_weather_suggestion


class ChallengeListAPIView(generics.ListAPIView):
    """Daftar challenge terbit dengan filter pencarian dan status."""

    serializer_class = ChallengeListSerializer
    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def _joined_challenge_ids(self):
        if not hasattr(self, "_cached_joined_ids"):
            user = self.request.user
            if user.is_authenticated:
                self._cached_joined_ids = set(
                    user.challenge_participations.values_list("challenge_id", flat=True)
                )
            else:
                self._cached_joined_ids = set()
        return self._cached_joined_ids

    def get_queryset(self):
        today = timezone.localdate()
        queryset = (
            Challenge.objects.filter(is_published=True)
            .select_related("badge")
            .annotate(participants_count=Count("participations"))
            .order_by("-created_at")
        )

        search_query = self.request.query_params.get("search", "").strip()
        if search_query:
            queryset = queryset.filter(
                Q(title__icontains=search_query)
                | Q(description__icontains=search_query)
            )

        status_filter = self.request.query_params.get("status", "all").strip().lower()
        if status_filter == "my":
            if not self.request.user.is_authenticated:
                return queryset.none()
            queryset = queryset.filter(id__in=self._joined_challenge_ids())
        elif status_filter == "active":
            queryset = queryset.filter(start_date__lte=today, end_date__gte=today)
        elif status_filter == "upcoming":
            queryset = queryset.filter(start_date__gt=today)
        elif status_filter == "ended":
            queryset = queryset.filter(end_date__lt=today)

        return queryset

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["joined_challenge_ids"] = self._joined_challenge_ids()
        return context


class ChallengeDetailAPIView(APIView):
    """Detail challenge, status partisipasi, progres, streak, dan peringkat."""

    permission_classes = [AllowAny]

    def get(self, request, slug):
        challenge = get_object_or_404(
            Challenge.objects.filter(is_published=True)
            .select_related("badge")
            .annotate(participants_count=Count("participations")),
            slug=slug,
        )
        today = timezone.localdate()
        participation = None
        progress = None
        progress_records = []
        already_checked_in_today = False
        streak, best_streak = 0, 0
        earned_badge = False

        if request.user.is_authenticated:
            participation = (
                ChallengeParticipation.objects.filter(
                    challenge=challenge, user=request.user
                )
                .select_related("challenge__badge", "user")
                .first()
            )
            if participation is not None:
                progress, _ = services.evaluate(participation)
                records_qs = participation.progress_records.order_by("-progress_date")
                progress_records = list(records_qs)
                already_checked_in_today = any(
                    record.progress_date == today for record in progress_records
                )
                streak, best_streak = services.check_in_streaks(participation)

            if challenge.badge_id:
                earned_badge = UserBadge.objects.filter(
                    user=request.user, badge_id=challenge.badge_id
                ).exists()

        ranking, my_rank, ranked_total = [], None, 0
        if participation is not None or (
            request.user.is_authenticated and request.user.is_admin
        ):
            ranking, my_rank, ranked_total = services.leaderboard(
                challenge,
                viewer=request.user if request.user.is_authenticated else None,
            )

        joined_ids = {challenge.id} if participation is not None else set()
        challenge_data = ChallengeListSerializer(
            challenge,
            context={"request": request, "joined_challenge_ids": joined_ids},
        ).data

        return Response(
            {
                "challenge": challenge_data,
                "participation": (
                    ChallengeParticipationSerializer(participation).data
                    if participation is not None
                    else None
                ),
                "progress": (
                    ChallengeProgressSummarySerializer(progress).data
                    if progress is not None
                    else None
                ),
                "streak": {"current": streak, "best": best_streak},
                "already_checked_in_today": already_checked_in_today,
                "progress_records": ChallengeProgressRecordSerializer(
                    progress_records, many=True
                ).data,
                "earned_badge": earned_badge,
                "leaderboard": LeaderboardEntrySerializer(
                    ranking, many=True, context={"request": request}
                ).data,
                "my_rank": (
                    LeaderboardEntrySerializer(
                        my_rank, context={"request": request}
                    ).data
                    if my_rank is not None
                    else None
                ),
                "ranked_total": ranked_total,
            }
        )


class ChallengeJoinAPIView(APIView):
    """Gabung ke challenge yang sedang aktif."""

    permission_classes = [IsAuthenticated]

    def post(self, request, slug):
        challenge = get_object_or_404(Challenge, slug=slug, is_published=True)
        today = timezone.localdate()

        if challenge.end_date < today:
            return Response(
                {
                    "detail": (
                        "Challenge ini sudah berakhir, jadi nggak bisa diikuti lagi."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if challenge.start_date > today:
            return Response(
                {
                    "detail": (
                        "Challenge ini belum dimulai. Tunggu tanggal mulainya, ya."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        participation, created = ChallengeParticipation.objects.get_or_create(
            challenge=challenge, user=request.user
        )
        message = (
            f"Kamu sudah gabung di “{challenge.title}”. Semangat!"
            if created
            else "Kamu sudah ikut challenge ini."
        )
        return Response(
            {
                "message": message,
                "participation": ChallengeParticipationSerializer(participation).data,
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ChallengeLeaveAPIView(APIView):
    """Keluar dari challenge dan hapus progres partisipasi."""

    permission_classes = [IsAuthenticated]

    def post(self, request, slug):
        challenge = get_object_or_404(Challenge, slug=slug)
        participation = ChallengeParticipation.objects.filter(
            challenge=challenge, user=request.user
        ).first()
        if participation is None:
            return Response(
                {"detail": "Kamu belum ikut challenge ini."},
                status=status.HTTP_404_NOT_FOUND,
            )
        participation.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ChallengeProgressAPIView(APIView):
    """Catat atau perbarui check-in harian untuk challenge bertipe check-in."""

    permission_classes = [IsAuthenticated]

    def post(self, request, slug):
        challenge = get_object_or_404(Challenge, slug=slug, is_published=True)
        participation = get_object_or_404(
            ChallengeParticipation.objects.select_related("challenge__badge", "user"),
            challenge=challenge,
            user=request.user,
        )

        if challenge.is_tracked:
            return Response(
                {
                    "detail": (
                        "Challenge ini mencatat aktivitasmu otomatis, "
                        "nggak perlu check-in."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if challenge.status != "active":
            return Response(
                {"detail": "Challenge ini tidak sedang berjalan."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = CheckInInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        notes = serializer.validated_data["notes"].strip()

        today = timezone.localdate()
        record, created = ChallengeProgress.objects.get_or_create(
            participation=participation,
            progress_date=today,
            defaults={"notes": notes, "is_completed": True},
        )

        newly_earned_badge = None
        if not created:
            record.notes = notes
            record.is_completed = True
            record.save(update_fields=("notes", "is_completed", "updated_at"))
            progress = services.get_progress(participation)
            message = "Catatan hari ini sudah diperbarui."
        else:
            progress, newly_earned_badge = services.evaluate(participation)
            if participation.completed_at and newly_earned_badge is not None:
                message = (
                    f"Challenge selesai! Kamu dapat lencana "
                    f"“{newly_earned_badge.name}”."
                )
            elif participation.completed_at:
                message = "Challenge selesai! Kerja bagus!"
            else:
                message = f"Progres {date_format(today, 'j F Y')} tersimpan."

        streak, best_streak = services.check_in_streaks(participation)
        return Response(
            {
                "message": message,
                "record": ChallengeProgressRecordSerializer(record).data,
                "progress": ChallengeProgressSummarySerializer(progress).data,
                "streak": {"current": streak, "best": best_streak},
                "completed": progress["completed"],
                "newly_earned_badge": (
                    BadgeSerializer(newly_earned_badge).data
                    if newly_earned_badge is not None
                    else None
                ),
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ChallengeHistoryAPIView(APIView):
    """Riwayat challenge diikuti, statistik pribadi, dan koleksi lencana."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        tab = request.query_params.get("tab", "all").strip().lower()
        raw_participations = (
            ChallengeParticipation.objects.filter(user=request.user)
            .select_related("challenge__badge", "user")
            .prefetch_related("progress_records")
            .order_by("-created_at")
        )

        evaluated = []
        total_completed = 0
        joined_ids = set()

        for participation in raw_participations:
            progress, _ = services.evaluate(participation)
            is_completed = progress["completed"]
            if is_completed:
                total_completed += 1
            joined_ids.add(participation.challenge_id)
            evaluated.append((participation, progress, is_completed))

        total_joined = len(evaluated)
        total_ongoing = total_joined - total_completed
        total_checkins = ChallengeProgress.objects.filter(
            participation__user=request.user, is_completed=True
        ).count()

        if tab == "ongoing":
            filtered = [item for item in evaluated if not item[2]]
        elif tab == "completed":
            filtered = [item for item in evaluated if item[2]]
        else:
            filtered = evaluated

        participations_data = [
            {
                "id": participation.id,
                "challenge": ChallengeListSerializer(
                    participation.challenge,
                    context={"request": request, "joined_challenge_ids": joined_ids},
                ).data,
                "progress": ChallengeProgressSummarySerializer(progress).data,
                "created_at": participation.created_at,
                "completed_at": participation.completed_at,
            }
            for participation, progress, _ in filtered
        ]

        user_badges = (
            UserBadge.objects.filter(user=request.user)
            .select_related("badge", "challenge")
            .order_by("-awarded_at")
        )

        return Response(
            {
                "total_joined": total_joined,
                "total_ongoing": total_ongoing,
                "total_completed": total_completed,
                "total_checkins": total_checkins,
                "participations": participations_data,
                "user_badges": UserBadgeSerializer(user_badges, many=True).data,
            }
        )


class FeaturedBadgeAPIView(APIView):
    """Pasang atau lepas satu lencana utama pengguna."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = FeaturedBadgeInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user_badge_id = serializer.validated_data.get("user_badge_id")

        if (
            user_badge_id is not None
            and not UserBadge.objects.filter(
                user=request.user, pk=user_badge_id
            ).exists()
        ):
            return Response(
                {"detail": "Lencana tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        services.set_featured_badge(request.user, user_badge_id)
        return Response(
            {
                "user_badge_id": user_badge_id,
                "detail": (
                    "Lencana utama diperbarui."
                    if user_badge_id is not None
                    else "Lencana utama dilepas."
                ),
            }
        )


class CommunityGoalListAPIView(APIView):
    """Daftar target komunitas aktif beserta kontribusi pengguna."""

    permission_classes = [AllowAny]

    def get(self, request):
        include_all = request.query_params.get("all") in ("1", "true")
        goals = services.community_goals(request.user, limit=None if include_all else 3)
        return Response(CommunityGoalProgressSerializer(goals, many=True).data)


class WeatherAdviceAPIView(APIView):
    """Proxy server-side saran aktivitas hijau berdasarkan cuaca Open-Meteo."""

    permission_classes = [AllowAny]

    def get(self, request):
        lat = request.query_params.get("lat")
        lon = request.query_params.get("lon")
        return Response(get_current_weather_suggestion(lat=lat, lon=lon))


def _todo_rows(challenge, done_ids):
    return [
        {"id": todo.pk, "title": todo.title, "done": todo.pk in done_ids}
        for todo in challenge.todos.all()
    ]


class ChallengeTodoListAPIView(APIView):
    """Langkah TODO sebuah challenge, dengan centang milik pengguna jika ikut."""

    permission_classes = [AllowAny]

    def get(self, request, slug):
        challenge = get_object_or_404(Challenge, slug=slug, is_published=True)
        participation = None
        if request.user.is_authenticated:
            participation = ChallengeParticipation.objects.filter(
                challenge=challenge, user=request.user
            ).first()
        done_ids = (
            set(participation.todo_completions.values_list("todo_id", flat=True))
            if participation
            else set()
        )
        return Response(
            {
                "joined": participation is not None,
                "completed": bool(participation and participation.completed_at),
                "todos": _todo_rows(challenge, done_ids),
                "progress": services.todo_progress(participation)
                if participation
                else {
                    "done": 0,
                    "total": challenge.todos.count(),
                    "percent": 0,
                },
            }
        )


class ChallengeTodoAPIView(APIView):
    """POST mencentang satu langkah, DELETE membatalkan centangnya."""

    permission_classes = [IsAuthenticated]

    def _change(self, request, slug, todo_id, done):
        challenge = get_object_or_404(Challenge, slug=slug, is_published=True)
        todo = get_object_or_404(ChallengeTodo, pk=todo_id, challenge=challenge)
        participation = ChallengeParticipation.objects.filter(
            challenge=challenge, user=request.user
        ).first()
        if participation is None:
            raise PermissionDenied("Gabung challenge ini dulu, ya.")
        if challenge.status != "active":
            return Response(
                {"detail": "Challenge ini tidak sedang berjalan."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        newly_done, badge = services.set_todo(participation, todo, done)
        participation.refresh_from_db()
        done_ids = set(participation.todo_completions.values_list("todo_id", flat=True))
        return Response(
            {
                "todo": {"id": todo.pk, "title": todo.title, "done": done},
                "newly_done": newly_done,
                "progress": services.todo_progress(participation),
                "challenge_completed": participation.completed_at is not None,
                "newly_earned_badge": (
                    BadgeSerializer(badge).data if badge is not None else None
                ),
                "todos": _todo_rows(challenge, done_ids),
            }
        )

    def post(self, request, slug, todo_id):
        return self._change(request, slug, todo_id, True)

    def delete(self, request, slug, todo_id):
        return self._change(request, slug, todo_id, False)


class MyTodoChallengesAPIView(APIView):
    """Challenge yang diikuti pengguna dan punya TODO, beserta progresnya."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        participations = (
            ChallengeParticipation.objects.filter(
                user=request.user, challenge__is_published=True
            )
            .select_related("challenge")
            .prefetch_related("challenge__todos", "todo_completions")
            .order_by("completed_at", "challenge__end_date")
        )
        rows = []
        for participation in participations:
            todos = list(participation.challenge.todos.all())
            if not todos:
                continue
            done_ids = {c.todo_id for c in participation.todo_completions.all()}
            total = len(todos)
            done = sum(1 for todo in todos if todo.pk in done_ids)
            upcoming = next((t for t in todos if t.pk not in done_ids), None)
            rows.append(
                {
                    "slug": participation.challenge.slug,
                    "title": participation.challenge.title,
                    "status": participation.challenge.status,
                    "end_date": participation.challenge.end_date,
                    "completed": participation.completed_at is not None,
                    "progress": {
                        "done": done,
                        "total": total,
                        "percent": int(done * 100 / total),
                    },
                    "next_todo": upcoming.title if upcoming else None,
                }
            )
        return Response({"results": rows})
