import json

from django.test import TestCase

from literev.libs.select_functions import get_filtered_document, get_filters
from literev.models import Cluster, ClusterElement, Document, Project


class FilterTests(TestCase):
    def setUp(self):
        self.project = Project.objects.create(name="Test Project")

        self.cluster = Cluster.objects.create(
            project=self.project, topic="Test Topic", summary="Summary"
        )

        self.doc1 = Document.objects.create(
            project=self.project,
            standards="Test Standard",
            result="YES",
            decision_date="2023-06-01",
        )
        self.doc2 = Document.objects.create(
            project=self.project,
            standards="Another Standard",
            result="NO",
            decision_date="2023-07-01",
        )

        ClusterElement.objects.create(
            pos_x=1.0, pos_y=1.0, document=self.doc1, cluster=self.cluster
        )
        ClusterElement.objects.create(
            pos_x=2.0, pos_y=2.0, document=self.doc2, cluster=self.cluster
        )

    def test_get_filters_valid(self):
        post_data = {
            "filter-union-0": json.dumps({"Topic": ["Test Topic"]}),
            "filter-exclude-0": json.dumps({"Norm": ["Some Norm"]}),
        }
        expected_filters = {
            "filter-union-0": {"Topic": ["Test Topic"]},
            "filter-exclude-0": {"Norm": ["Some Norm"]},
        }
        self.assertEqual(get_filters(post_data), expected_filters)

    def test_get_filters_invalid_json(self):
        post_data = {"filter-union-0": "invalid json"}
        expected_filters = {}
        self.assertEqual(get_filters(post_data), expected_filters)

    def test_get_filters_empty_value(self):
        post_data = {"filter-union-0": "{}"}
        expected_filters = {}
        self.assertEqual(get_filters(post_data), expected_filters)

    def test_get_filters_no_filters(self):
        post_data = {}
        expected_filters = {}
        self.assertEqual(get_filters(post_data), expected_filters)

    def test_get_filtered_document_union(self):
        self.dummy_topic = "1: Test Topic"
        filters = {
            "filter-union-0": {"Topic": [self.dummy_topic]},
            "filter-exclude-0": {"Norm": [self.dummy_topic]},
        }

        result_docs = get_filtered_document(self.project, filters)

        expected_docs = sorted(
            [self.doc1.id, self.doc2.id]
        )  # Sort expected IDs

        self.assertEqual(sorted(result_docs), expected_docs)
        filters = {
            "filter-union-0": {"Topic": ["1: Test Topic"]},
            "filter-exclude-0": {"Norm": ["Test Standard"]},
        }

        expected_docs = [self.doc2.id]
        result_docs = get_filtered_document(self.project, filters)

        self.assertEqual(result_docs, expected_docs)

    def test_get_filtered_document_exclude(self):
        filters = {"filter-exclude-0": {"Norm": ["Test Standard"]}}
        expected_docs = [self.doc2.pk]
        result_docs = get_filtered_document(self.project, filters)
        self.assertEqual(result_docs, expected_docs)

    def test_get_filtered_document_combination(self):
        filters = {
            "filter-union-0": {"Topic": ["1: Test Topic"]},
            "filter-exclude-0": {"Norm": ["Test Standard"]},
        }

        expected_docs = [self.doc2.id]

        result_docs = get_filtered_document(self.project, filters)

        self.assertEqual(result_docs, expected_docs)

    def test_get_filtered_document_no_filters(self):
        filters = {}
        expected_docs = [self.doc1.pk, self.doc2.pk]
        result_docs = get_filtered_document(self.project, filters)
        self.assertEqual(result_docs, expected_docs)
