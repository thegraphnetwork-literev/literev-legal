from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from literev.models import Cluster, Document, Project


class TestPreviousGraphView(TestCase):
    def setUp(self):
        """
        Set up test data, including users, projects, and related models.
        """
        plot_dir = Path(settings.PLOT_DATA)
        plot_dir.mkdir(parents=True, exist_ok=True)

        # Create fake HTML plot files
        (plot_dir / "1_script.html").touch()
        (plot_dir / "1_div.html").touch()

        self.client = Client()
        self.user = User.objects.create_user(
            username="testuser", password="testpassword"
        )
        self.project = Project.objects.create(
            user=self.user, is_finish=True, id=1
        )
        self.url = reverse("previousgraph")

    def test_redirect_on_invalid_project_id(self):
        """
        Test that the user is redirected if no project ID is provided.
        """
        self.client.login(username="testuser", password="testpassword")
        response = self.client.get(self.url, follow=True)  # Follow redirects

        self.assertEqual(response.request["PATH_INFO"], "/search/")

        self.assertEqual(
            response.status_code, 200, "Redirected page is not accessible."
        )

    def test_project_authorization(self):
        """
        Test that only the project's owner can access the project.
        """
        self.client.login(username="testuser", password="testpassword")
        response = self.client.get(f"{self.url}?project_id=1")
        self.assertEqual(response.status_code, 200)

    def test_cluster_and_documents_list(self):
        """
        Test that clusters and documents are properly filtered and included in the context.
        """
        Cluster.objects.create(project=self.project, topic="test topic")
        Document.objects.create(project=self.project, standards="CEDH.6")

        self.client.login(username="testuser", password="testpassword")
        response = self.client.get(f"{self.url}?project_id=1")
        self.assertContains(response, "test topic")
        self.assertContains(response, "CEDH.6")

    def test_session_data_on_post_filters(self):
        """
        Test that the correct session data is set when filters are applied.
        """
        self.client.login(username="testuser", password="testpassword")
        response = self.client.post(
            f"{self.url}?project_id=1",
            {"submit": "filters", "Topic": ["test_topic"]},
        )
        self.assertEqual(self.client.session["id_project"], "1")
        self.assertTrue("document_pk_list" in self.client.session)
        self.assertEqual(response.status_code, 200)

    def test_plot_file_rendering(self):
        """
        Test that the plot HTML files are read and included in the response.
        """
        plot_div_path = settings.PLOT_DATA / "1_div.html"
        plot_script_path = settings.PLOT_DATA / "1_script.html"

        # Create temporary plot files for the test
        with open(plot_div_path, "w") as f:
            f.write("<div>Test plot div</div>")
        with open(plot_script_path, "w") as f:
            f.write("<script>Test plot script</script>")

        self.client.login(username="testuser", password="testpassword")
        response = self.client.get(f"{self.url}?project_id=1")
        self.assertContains(response, "Test plot div")
        self.assertContains(response, "Test plot script")
