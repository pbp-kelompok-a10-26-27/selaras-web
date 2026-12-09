from django.contrib.auth import authenticate
from django.db import IntegrityError
from django.db.models import Count, Exists, OuterRef, Prefetch
from django.utils.datastructures import MultiValueDict
from rest_framework import serializers, status, viewsets
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from apps.core.permissions import is_admin, is_user

from .forms import FeedCommentForm, FeedPostForm
from .models import Comment, Like, Post


class FeedLoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(trim_whitespace=False, write_only=True)


class FeedLoginThrottle(AnonRateThrottle):
    scope = "feed_login"


class FeedWriteThrottle(UserRateThrottle):
    scope = "feed_write"


class FeedTokenLoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [FeedLoginThrottle]

    def post(self, request):
        credentials = FeedLoginSerializer(data=request.data)
        credentials.is_valid(raise_exception=True)
        user = authenticate(
            request,
            username=credentials.validated_data["username"],
            password=credentials.validated_data["password"],
        )
        if user is None or not (is_user(user) or is_admin(user)):
            raise AuthenticationFailed("Username atau password tidak valid.")

        token, _ = Token.objects.get_or_create(user=user)
        return Response(
            {
                "token": token.key,
                "user": {
                    "id": str(user.pk),
                    "name": user.get_full_name().strip() or user.get_username(),
                },
            }
        )


class FeedTokenLogoutView(APIView):
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if isinstance(request.auth, Token):
            request.auth.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class FeedAuthorSerializer(serializers.Serializer):
    id = serializers.CharField(source="pk")
    name = serializers.SerializerMethodField()
    username = serializers.CharField(source="get_username")
    avatar_url = serializers.SerializerMethodField()

    def get_name(self, user):
        return user.get_full_name().strip() or user.get_username()

    def get_avatar_url(self, user):
        """The profile photo's full address, or "" when there is none."""
        if not user.avatar:
            return ""
        request = self.context.get("request")
        return (
            request.build_absolute_uri(user.avatar.url) if request else user.avatar.url
        )


class FeedPostSerializer(serializers.ModelSerializer):
    author = FeedAuthorSerializer(read_only=True)
    challenge = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()
    images = serializers.SerializerMethodField()
    like_count = serializers.IntegerField(read_only=True)
    comment_count = serializers.IntegerField(read_only=True)
    liked_by_me = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()

    class Meta:
        model = Post
        fields = (
            "id",
            "content",
            "image_url",
            "images",
            "author",
            "challenge",
            "like_count",
            "comment_count",
            "liked_by_me",
            "is_owner",
            "created_at",
            "updated_at",
        )

    def get_challenge(self, post):
        if post.challenge_id is None:
            return None
        return {"id": post.challenge_id, "title": post.challenge.title}

    def get_image_url(self, post):
        # The first photo, for clients that only show one
        images = self.get_images(post)
        return images[0] if images else None

    def get_images(self, post):
        request = self.context["request"]
        return [
            request.build_absolute_uri(photo.image.url) for photo in post.images.all()
        ]

    def get_liked_by_me(self, post):
        return bool(getattr(post, "liked_by_me", False))

    def get_is_owner(self, post):
        user = self.context["request"].user
        return user.is_authenticated and post.author_id == user.pk


class FeedCommentSerializer(serializers.ModelSerializer):
    author = FeedAuthorSerializer(read_only=True)
    is_owner = serializers.SerializerMethodField()
    replies = serializers.SerializerMethodField()

    class Meta:
        model = Comment
        fields = (
            "id",
            "post_id",
            "parent_id",
            "content",
            "author",
            "is_owner",
            "created_at",
            "updated_at",
            "replies",
        )

    def get_is_owner(self, comment):
        user = self.context["request"].user
        return user.is_authenticated and comment.author_id == user.pk

    def get_replies(self, comment):
        if self.context.get("include_replies") is False:
            return []
        replies = comment.replies.all()
        return FeedCommentSerializer(
            replies,
            many=True,
            context={**self.context, "include_replies": False},
        ).data


class FeedPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = "per_page"
    max_page_size = 50

    def get_paginated_response(self, data):
        return Response(
            {
                "data": data,
                "meta": {
                    "page": self.page.number,
                    "per_page": self.page.paginator.per_page,
                    "total_items": self.page.paginator.count,
                    "total_pages": self.page.paginator.num_pages,
                },
            }
        )


class FeedRolePermission(BasePermission):
    message = "Peran tidak diizinkan."

    def has_permission(self, request, view):
        return is_user(request.user) or is_admin(request.user)

    def has_object_permission(self, request, view, obj):
        if view.action == "destroy":
            return is_admin(request.user) or obj.author_id == request.user.pk
        return True


class FeedPostViewSet(viewsets.ModelViewSet):
    serializer_class = FeedPostSerializer
    pagination_class = FeedPagination
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_permissions(self):
        if self.action in ("list", "retrieve") or (
            self.action == "comments" and self.request.method == "GET"
        ):
            return [AllowAny()]
        return [IsAuthenticated(), FeedRolePermission()]

    def get_throttles(self):
        if self.action in ("list", "retrieve") or (
            self.action == "comments" and self.request.method == "GET"
        ):
            return []
        return [FeedWriteThrottle()]

    def get_queryset(self):
        user = self.request.user
        liked_by_user = Like.objects.filter(
            post_id=OuterRef("pk"), user_id=user.pk if user.is_authenticated else None
        )
        queryset = (
            Post.objects.select_related("author", "challenge")
            .prefetch_related("images")
            .annotate(
                like_count=Count("likes", distinct=True),
                comment_count=Count("comments", distinct=True),
                liked_by_me=Exists(liked_by_user),
            )
            .order_by("-created_at", "-id")
        )
        mine = self.request.query_params.get("mine")
        if mine not in (None, "true", "false"):
            raise ValidationError({"mine": "Nilai mine harus true atau false."})
        if mine == "true":
            queryset = queryset.filter(author_id=user.pk)

        challenge_id = self.request.query_params.get("challenge_id")
        if challenge_id is not None:
            try:
                parsed_id = int(challenge_id)
            except (TypeError, ValueError) as error:
                raise ValidationError(
                    {"challenge_id": "Challenge harus berupa integer positif."}
                ) from error
            if parsed_id < 1:
                raise ValidationError(
                    {"challenge_id": "Challenge harus berupa integer positif."}
                )
            queryset = queryset.filter(challenge_id=parsed_id)
        return queryset

    def create(self, request, *args, **kwargs):
        # "image" is the documented single-photo field; the form reads "images"
        photos = request.FILES.getlist("images") + request.FILES.getlist("image")
        form = FeedPostForm(
            request.user,
            data=request.data,
            files=MultiValueDict({"images": photos}),
        )
        if not form.is_valid():
            raise ValidationError(form.errors)
        post = form.save(request.user)
        post = self.get_queryset().get(pk=post.pk)
        return Response(
            self.get_serializer(post).data,
            status=status.HTTP_201_CREATED,
            headers={"Location": f"/api/v1/feed/posts/{post.pk}/"},
        )

    def perform_destroy(self, instance):
        from .views import delete_post

        delete_post(instance)

    @action(
        detail=True,
        methods=["post", "delete"],
        permission_classes=[IsAuthenticated, FeedRolePermission],
    )
    def like(self, request, pk=None):
        post = self.get_object()
        if request.method == "POST":
            try:
                _, created = Like.objects.get_or_create(post=post, user=request.user)
            except IntegrityError:
                created = False
            liked = True
        else:
            Like.objects.filter(post=post, user=request.user).delete()
            created = False
            liked = False
        like_count = Like.objects.filter(post=post).count()
        return Response(
            {
                "data": {
                    "post_id": post.pk,
                    "liked": liked,
                    "like_count": like_count,
                }
            },
            status=(
                status.HTTP_201_CREATED
                if request.method == "POST" and created
                else status.HTTP_200_OK
            ),
        )

    @action(
        detail=True,
        methods=["get", "post"],
        permission_classes=[AllowAny],
        parser_classes=[JSONParser],
    )
    def comments(self, request, pk=None):
        post = self.get_object()
        if request.method == "POST":
            if not (is_user(request.user) or is_admin(request.user)):
                raise AuthenticationFailed("Autentikasi diperlukan.")
            form = FeedCommentForm(data=request.data)
            if not form.is_valid():
                raise ValidationError(form.errors)
            comment = form.save(commit=False)
            comment.post = post
            comment.author = request.user
            comment.save()
            return Response(
                {
                    "data": FeedCommentSerializer(
                        comment, context=self.get_serializer_context()
                    ).data
                },
                status=status.HTTP_201_CREATED,
            )

        comments = (
            Comment.objects.filter(post=post, parent__isnull=True)
            .select_related("author")
            .prefetch_related(
                Prefetch(
                    "replies",
                    queryset=Comment.objects.select_related("author").order_by(
                        "created_at", "id"
                    ),
                )
            )
            .order_by("created_at", "id")
        )
        page = self.paginate_queryset(comments)
        serializer = FeedCommentSerializer(
            page if page is not None else comments,
            many=True,
            context=self.get_serializer_context(),
        )
        if page is not None:
            return self.paginator.get_paginated_response(serializer.data)
        return Response({"data": serializer.data})
