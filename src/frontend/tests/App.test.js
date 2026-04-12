import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import App from "../src/App";

const baseContext = {
  api: {
    historicalDeleteAll: "/api/project/historical/delete-all/",
    historicalProjects: "/api/project/historical/",
    projectApiBase: "/api/project/projects/",
    projectDeleteBase: "/api/project/projects/",
    runningProjects: "/api/project/running/",
    searchConvertQuery: "/api/project/search/convert-query/",
    searchPreview: "/api/project/search/preview/",
    searchProjects: "/api/project/search/projects/",
    searchValidate: "/api/project/search/validate/",
  },
  appName: "LiteRev Legal",
  search: {
    clusteringMinDocuments: 12,
    sources: [
      {
        label: "Chambre Administrative",
        value: "chambre_administrative",
      },
      {
        label: "Chambre Penale",
        value: "chambre_penale",
      },
      {
        label: "Chambre Civile",
        value: "chambre_civile",
      },
    ],
  },
  urls: {
    blog: "/blog/",
    company: "/company/",
    historicalpage: "/historicalpage/",
    home: "/",
    projectBase: "/project/",
    login: "/accounts/login/",
    logout: "/accounts/logout/",
    product: "/product/",
    running: "/running/",
    search: "/search/",
    team: "/team/",
  },
  user: {
    email: "",
    isAuthenticated: false,
  },
};

const authenticatedContext = {
  ...baseContext,
  user: {
    email: "lawyer@example.com",
    isAuthenticated: true,
  },
};

function jsonResponse(payload) {
  return {
    json: async () => payload,
    ok: true,
  };
}

function renderAppAt(pathname, context = baseContext) {
  window.history.pushState({}, "", pathname);
  return render(<App initialContext={context} />);
}

afterEach(() => {
  jest.restoreAllMocks();
  delete global.fetch;
});

describe("App", () => {
  it("renders the migrated home page from router state", () => {
    renderAppAt("/");

    expect(
      screen.getByRole("heading", {
        name: /smarter research\. better insights\./i,
      })
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /get started/i })).toHaveAttribute(
      "href",
      "/search/"
    );
  });

  it("renders the migrated search page from router state", () => {
    renderAppAt("/search/", authenticatedContext);

    expect(
      screen.getByRole("heading", { name: /project search/i })
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/project name/i)).toBeInTheDocument();
    expect(
      screen.getByText(/minimum number of documents for clustering/i)
    ).toHaveTextContent("12");
  });

  it("evaluates searches from the React search page", async () => {
    global.fetch = jest.fn().mockResolvedValue(
      jsonResponse({
        can_cluster: true,
        can_continue: true,
        clustering_min_documents: 12,
        natural_language_query: "",
        project_name: "Housing rights",
        query: '"contrat" AND "résiliation"',
        range_begin_date: "2020-01-01",
        range_end_date: "2020-12-31",
        selected_indices: ["chambre_administrative"],
        total_documents: 42,
      })
    );

    renderAppAt("/search/", authenticatedContext);

    fireEvent.change(screen.getByLabelText(/project name/i), {
      target: { value: "Housing rights" },
    });
    fireEvent.change(screen.getByLabelText(/boolean query/i), {
      target: { value: '"contrat" AND "résiliation"' },
    });
    fireEvent.change(screen.getByLabelText(/decision date from/i), {
      target: { value: "2020-01-01" },
    });
    fireEvent.change(screen.getByLabelText(/decision date to/i), {
      target: { value: "2020-12-31" },
    });
    fireEvent.click(screen.getByRole("button", { name: /evaluate/i }));

    expect(await screen.findByText(/42 documents\./i)).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith(
      "/api/project/search/preview/",
      expect.objectContaining({
        method: "POST",
      })
    );
    expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual(
      expect.objectContaining({
        project_name: "Housing rights",
        query: '"contrat" AND "résiliation"',
        selected_indices: ["chambre_administrative"],
      })
    );
  });

  it("renders the running projects page from router state", async () => {
    global.fetch = jest.fn().mockResolvedValue(
      jsonResponse({
        projects: [
          {
            best_dbcv: 0,
            can_delete: true,
            can_open_project: true,
            can_restart: true,
            creation_date: "2026-04-12",
            id: 5,
            is_finish: false,
            is_shared: false,
            name: "Running Alpha",
            processed_documents: 2,
            progress: {
              kind: "progress",
              label: "2/10",
              message: "Collecting documents",
              percentage: 20,
            },
            project_url: "/project/5/",
            query: '"alpha"',
            range_begin_date: "2020-01-01",
            range_end_date: "2020-12-31",
            selected_indices: ["chambre_administrative"],
            step: "getting_documents",
            step_label: "Getting_Documents",
            total_documents: 10,
          },
        ],
      })
    );

    renderAppAt("/running/", authenticatedContext);

    expect(
      await screen.findByRole("heading", { name: /project status/i })
    ).toBeInTheDocument();
    expect(await screen.findByText(/running alpha/i)).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith(
      "/api/project/running/",
      expect.objectContaining({ credentials: "same-origin" })
    );
  });

  it("filters historical projects from the React page", async () => {
    global.fetch = jest
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          projects: [],
          query_filter: "",
          sort_type: "more_documents_first",
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          projects: [
            {
              best_dbcv: 0.321,
              can_delete: true,
              can_open_project: true,
              can_restart: false,
              creation_date: "2026-04-12",
              id: 9,
              is_finish: true,
              is_shared: false,
              name: "Historical Water",
              processed_documents: 3,
              progress: { kind: "status", label: "Completed", message: "Completed" },
              project_url: "/project/9/",
              query: "water rights",
              range_begin_date: "2020-01-01",
              range_end_date: "2020-12-31",
              selected_indices: ["chambre_administrative"],
              step: "plotting",
              step_label: "Plotting",
              total_documents: 3,
            },
          ],
          query_filter: "water",
          sort_type: "less_documents_first",
        })
      );

    renderAppAt("/historicalpage/", authenticatedContext);

    expect(
      await screen.findByRole("heading", { name: /historical search/i })
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/^search$/i), {
      target: { value: "water" },
    });
    fireEvent.change(screen.getByLabelText(/sorting type/i), {
      target: { value: "less_documents_first" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^search$/i }));

    expect(await screen.findByText(/historical water/i)).toBeInTheDocument();
    expect(await screen.findByText(/filter by keywords: water/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(global.fetch).toHaveBeenLastCalledWith(
        "/api/project/historical/?search=water&sort_type=less_documents_first",
        expect.objectContaining({ credentials: "same-origin" })
      );
    });
  });


  it("renders the project overview page from router state", async () => {
    global.fetch = jest.fn().mockResolvedValue(
      jsonResponse({
        cluster_summaries: [
          {
            cluster_id: 3,
            cluster_order: 1,
            representative_document: {
              decision_type: "Decision",
              document_id: "DOC-001",
              procedure_type: "Appeal",
              result: "ADMIS",
            },
            summary_text: "",
            topic: "housing, rights, tenancy",
            topic_color: "#ff00ff",
            topic_label: "housing, rights, tenancy",
            total_documents: 5,
          },
        ],
        filters: {
          refinement_count: 1,
          refinement_limit: 15,
          types: [
            {
              input_kind: "text",
              label: "Keyword Search",
              options: [],
              placeholder: "Criteria",
              value: "Keyword",
            },
          ],
        },
        no_clusters: false,
        plot: null,
        project: {
          best_dbcv: 0.42,
          can_ask_top_docs: true,
          can_delete: true,
          creation_date: "2026-04-12",
          id: 5,
          is_finish: true,
          is_running: false,
          is_shared: false,
          name: "Overview Project",
          natural_language_query: "",
          processed_documents: 5,
          progress: { kind: "status", label: "Plotting", message: "Plotting" },
          query: '"housing"',
          range_begin_date: "2020-01-01",
          range_end_date: "2020-12-31",
          selected_indices: ["chambre_administrative"],
          step: "plotting",
          step_label: "Plotting",
          total_documents: 5,
        },
        refinements: [
          {
            can_delete: true,
            filters: {},
            id: 9,
            name: "Initial refinement",
            open_url: "/tableselect/5/9/",
            owner_name: "lawyer@example.com",
          },
        ],
      })
    );

    renderAppAt("/project/5/", authenticatedContext);

    expect(
      await screen.findByRole("heading", { name: /project: overview project/i })
    ).toBeInTheDocument();
    expect(await screen.findByText(/cluster summary table/i)).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith(
      "/api/project/projects/5/overview/",
      expect.objectContaining({ method: "GET" })
    );
  });

  it("previews refinements from the project overview page", async () => {
    global.fetch = jest
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          cluster_summaries: [],
          filters: {
            refinement_count: 0,
            refinement_limit: 15,
            types: [
              {
                input_kind: "text",
                label: "Keyword Search",
                options: [],
                placeholder: "Criteria",
                value: "Keyword",
              },
            ],
          },
          no_clusters: true,
          plot: null,
          project: {
            best_dbcv: 0.42,
            can_ask_top_docs: true,
            can_delete: true,
            creation_date: "2026-04-12",
            id: 5,
            is_finish: true,
            is_running: false,
            is_shared: false,
            name: "Overview Project",
            natural_language_query: "",
            processed_documents: 5,
            progress: { kind: "status", label: "Plotting", message: "Plotting" },
            query: '"housing"',
            range_begin_date: "2020-01-01",
            range_end_date: "2020-12-31",
            selected_indices: ["chambre_administrative"],
            step: "plotting",
            step_label: "Plotting",
            total_documents: 5,
          },
          refinements: [],
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          can_continue: true,
          filters: {},
          number_documents: 5,
        })
      );

    renderAppAt("/project/5/", authenticatedContext);

    await screen.findByRole("heading", { name: /project: overview project/i });
    fireEvent.click(screen.getByRole("button", { name: /see all documents/i }));

    expect(
      await screen.findByText(/the refinement contains 5 documents\./i)
    ).toBeInTheDocument();
    expect(global.fetch).toHaveBeenLastCalledWith(
      "/api/project/projects/5/filters/preview/",
      expect.objectContaining({ method: "POST" })
    );
  });

  it("renders the migrated team page from router state", () => {
    renderAppAt("/team/");

    expect(
      screen.getByRole("heading", {
        name: /meet the team behind literev legal\./i,
      })
    ).toBeInTheDocument();
    expect(screen.getByText(/aziza merzouki/i)).toBeInTheDocument();
  });

  it("renders placeholder pages for routes without migrated content", () => {
    renderAppAt("/product/");

    expect(screen.getByRole("heading", { name: /product/i })).toBeInTheDocument();
    expect(screen.getByText(/coming soon/i)).toBeInTheDocument();
  });

  it("renders authenticated navigation state", () => {
    renderAppAt("/", authenticatedContext);

    expect(screen.getByText(/lawyer@example\.com/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /running/i })).toHaveAttribute(
      "href",
      "/running/"
    );
    expect(screen.getByRole("link", { name: /history/i })).toHaveAttribute(
      "href",
      "/historicalpage/"
    );
    expect(screen.getByRole("link", { name: /logout/i })).toHaveAttribute(
      "href",
      "/accounts/logout/"
    );
  });
});
