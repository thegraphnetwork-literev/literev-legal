import { render, screen } from "@testing-library/react";

import App from "../src/App";

const baseShellContext = {
  appName: "LiteRev Legal",
  currentPath: "/",
  urls: {
    home: "/",
    search: "/search/",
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

describe("App", () => {
  it("renders the migrated home page from the current path", () => {
    render(<App shellContext={baseShellContext} />);

    expect(
      screen.getByRole("heading", {
        name: /smarter research\. better insights\./i,
      })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /get started/i })
    ).toHaveAttribute("href", "/search/");
  });

  it("renders the migrated team page from the current path", () => {
    render(
      <App
        shellContext={{
          ...baseShellContext,
          currentPath: "/team/",
        }}
      />
    );

    expect(
      screen.getByRole("heading", { name: /meet the team/i })
    ).toBeInTheDocument();
    expect(screen.getByText(/aziza merzouki/i)).toBeInTheDocument();
  });

  it("renders placeholder pages for routes without migrated content", () => {
    render(
      <App
        shellContext={{
          ...baseShellContext,
          currentPath: "/product/",
        }}
      />
    );

    expect(
      screen.getByRole("heading", { name: /product/i })
    ).toBeInTheDocument();
    expect(screen.getByText(/stage 1 migration/i)).toBeInTheDocument();
  });

  it("renders authenticated navigation state", () => {
    render(
      <App
        shellContext={{
          ...baseShellContext,
          user: {
            email: "lawyer@example.com",
            isAuthenticated: true,
          },
        }}
      />
    );

    expect(screen.getByText(/lawyer@example\.com/i)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /logout/i })
    ).toHaveAttribute("href", "/accounts/logout/");
  });
});
