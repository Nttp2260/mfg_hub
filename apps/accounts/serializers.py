from rest_framework import serializers

from .models import Member


class MemberSerializer(serializers.ModelSerializer):
    roles = serializers.SerializerMethodField()

    class Meta:
        model = Member
        fields = ["id", "emp_id", "username", "name", "email", "department", "is_local", "roles"]

    def get_roles(self, member):
        """{ app: { role, roleName, allAreas, areas: [names] } } for every app the member may use."""
        from apps.core.permissions import app_roles
        return app_roles(member)
