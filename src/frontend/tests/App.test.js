import { fireEvent, render, screen } from "@testing-library/react";

import App from "../src/App";

const baseContext = {
  api: {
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
    home: "/",
    search: "/search/",
    running: "/running/",
    team: "/team/",
    product: "/product/",
    company: "/company/",
    blog: "/blog/",
    login: "/accounts/login/",
    logout: "/accounts/logout/",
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
    global.fetch = jest.fn().mockResolvedValue({
      json: async () => ({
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
      }),
      ok: true,
    });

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
    expect(screen.getByRole("link", { name: /logout/i })).toHaveAttribute(
      "href",
      "/accounts/logout/"
    );
  });
});
