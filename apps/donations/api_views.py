from rest_framework import generics
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.permissions import AllowAny, IsAuthenticated

from .models import Campaign, Donation
from .serializers import (
    CampaignDetailSerializer,
    CampaignListSerializer,
    DonationCreateSerializer,
    DonationHistorySerializer,
)
from .services import campaign_queryset


class CampaignListAPIView(generics.ListAPIView):
    queryset = (
        campaign_queryset()
        .filter(status=Campaign.Status.PUBLISHED)
        .order_by("-created_at")
    )
    serializer_class = CampaignListSerializer
    permission_classes = [AllowAny]


class CampaignDetailAPIView(generics.RetrieveAPIView):
    queryset = campaign_queryset().filter(status=Campaign.Status.PUBLISHED)
    serializer_class = CampaignDetailSerializer
    permission_classes = [AllowAny]
    lookup_field = "slug"


class DonationCreateAPIView(generics.CreateAPIView):
    serializer_class = DonationCreateSerializer
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        serializer.save(donor=self.request.user)


class DonationHistoryAPIView(generics.ListAPIView):
    serializer_class = DonationHistorySerializer
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            Donation.objects.filter(donor=self.request.user)
            .select_related("campaign")
            .order_by("-created_at")
        )
