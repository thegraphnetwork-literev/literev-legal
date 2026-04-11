import { useEffect, useMemo, useState } from "react";

import "./App.css";

const TEAM_MEMBERS = [
  {
    name: "Aziza Merzouki",
    role: "Co-founder & CEO",
    imagePath: "images/team/aziza.jpeg",
  },
  {
    name: "Erol Orel",
    role: "Co-founder & CPO",
    imagePath: "images/team/erol.jpeg",
  },
  {
    name: "Olivia Keiser",
    role: "Chairman",
    imagePath: "images/team/olivia.jpeg",
  },
  {
    name: "Ivan Osagawara",
    role: "Lead Developer",
    imagePath: "images/team/ivan.jpeg",
  },
  {
    name: "Sandro Loch",
    role: "DevOps Engineer",
    imagePath: "images/team/sandro.jpeg",
  },
  {
    name: "John Ever Vino Duran",
    role: "Full-Stack Developer",
    imagePath: "images/team/ever.jpeg",
  },
  {
    name: "Mia Müller",
    role: "Head of Marketing",
    imagePath: "images/team/mia.png",
  },
];

const PARTNERS = [
  {
    name: "Université de Genève",
    imagePath: "images/partners/ug.png",
    url: "https://unige.ch/",
  },
  {
    name: "The Graph Network",
    imagePath: "images/partners/tgn.png",
    url: "https://thegraphnetwork.org/",
  },
  {
    name: "HUG",
    imagePath: "images/partners/hug2.png",
    url: "https://www.hug.ch/",
  },
  {
    name: "Open Science Labs",
    imagePath: "images/partners/osl.png",
    url: "https://www.opensciencelabs.org/",
  },
];

const PLACEHOLDER_COPY = {
  product: {
    heading: "Product",
    description:
      "The product page is being migrated into the React frontend. More details will land in a later stage.",
  },
  company: {
    heading: "Company",
    description:
      "The company page is now routed through the React shell while the detailed content is prepared.",
  },
  blog: {
    heading: "Blog",
    description:
      "The blog route is reserved in the React frontend and will receive migrated content in a later stage.",
  },
};

const PAGE_TITLES = {
  home: "LiteRev Legal",
  team: "LiteRev Legal | Team",
  product: "LiteRev Legal | Product",
  company: "LiteRev Legal | Company",
  blog: "LiteRev Legal | Blog",
};

const DEFAULT_APP_CONFIG = {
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

function staticAsset(path) {
  return `/static/${path}`;
}

function normalizePath(pathname) {
  if (!pathname) {
    return "/";
  }

  return pathname.endsWith("/") ? pathname : `${pathname}/`;
}

function resolvePageFromPath(pathname) {
  const normalizedPath = normalizePath(pathname);
  const routeMap = {
    "/": "home",
    "/team/": "team",
    "/product/": "product",
    "/company/": "company",
    "/blog/": "blog",
  };

  return routeMap[normalizedPath] ?? "home";
}

function readShellConfig() {
  const configElement = document.getElementById("literev-react-config");
  if (!configElement?.textContent) {
    return null;
  }

  try {
    return JSON.parse(configElement.textContent);
  } catch {
    return null;
  }
}

function getDefaultAppConfig() {
  return {
    ...DEFAULT_APP_CONFIG,
    currentPath: window.location.pathname,
  };
}

function normalizeShellConfig(shellConfig) {
  const fallbackConfig = getDefaultAppConfig();

  return {
    ...fallbackConfig,
    ...shellConfig,
    currentPath: shellConfig?.currentPath ?? fallbackConfig.currentPath,
    urls: {
      ...DEFAULT_APP_CONFIG.urls,
      ...(shellConfig?.urls ?? {}),
    },
    user: {
      ...DEFAULT_APP_CONFIG.user,
      ...(shellConfig?.user ?? {}),
    },
  };
}

function useResolvedPage(shellConfig) {
  const currentPath = shellConfig.currentPath || window.location.pathname;
  const page = resolvePageFromPath(currentPath);

  useEffect(() => {
    document.title = PAGE_TITLES[page] ?? shellConfig.appName;
  }, [page, shellConfig.appName]);

  return page;
}

function Navigation({ currentPage, urls, user }) {
  const [isExpanded, setIsExpanded] = useState(false);
  const navItems = [
    { key: "product", label: "Product", href: urls.product },
    { key: "company", label: "Company", href: urls.company },
    { key: "blog", label: "Blog", href: urls.blog },
    { key: "team", label: "Team", href: urls.team },
    { key: "search", label: "Search", href: urls.search },
  ];

  return (
    <header className="bg-dark fixed-top shadow-sm">
      <nav className="container navbar navbar-expand-lg navbar-dark bg-dark py-3">
        <div className="container-fluid px-0">
          <a className="navbar-brand d-flex align-items-center" href={urls.home}>
            <img
              alt="LiteRev logo"
              className="img-fluid"
              src={staticAsset("images/logo_sans_fond.png")}
              style={{ maxHeight: "40px" }}
            />
            <span className="fs-4 ms-2">
              Lite<span className="text-primary">Rev</span>
            </span>
          </a>
          <button
            aria-controls="react-shell-navigation"
            aria-expanded={isExpanded}
            aria-label="Toggle navigation"
            className="navbar-toggler"
            onClick={() => setIsExpanded((value) => !value)}
            type="button"
          >
            <span className="navbar-toggler-icon" />
          </button>
          <div
            className={`collapse navbar-collapse ${isExpanded ? "show" : ""}`}
            id="react-shell-navigation"
          >
            <ul className="navbar-nav ms-auto align-items-lg-center">
              {navItems.map((item) => (
                <li className="nav-item" key={item.key}>
                  <a
                    aria-current={currentPage === item.key ? "page" : undefined}
                    className={`nav-link fs-5 ${
                      currentPage === item.key ? "active" : ""
                    }`}
                    href={item.href}
                  >
                    {item.label}
                  </a>
                </li>
              ))}
              {user.isAuthenticated ? (
                <>
                  <li className="nav-item">
                    <span className="nav-link active fs-6 react-shell__user-email">
                      <i className="fa-regular fa-user me-2" />
                      {user.email}
                    </span>
                  </li>
                  <li className="nav-item">
                    <a className="nav-link fs-5" href={urls.logout}>
                      <i className="fa-solid fa-right-from-bracket me-2" />
                      Logout
                    </a>
                  </li>
                </>
              ) : (
                <li className="nav-item">
                  <a className="nav-link fs-5" href={urls.login}>
                    <i className="fa-solid fa-right-to-bracket me-2" />
                    Login
                  </a>
                </li>
              )}
            </ul>
          </div>
        </div>
      </nav>
    </header>
  );
}

function Footer() {
  return (
    <footer className="container react-shell__footer">
      <div className="d-flex flex-wrap justify-content-between align-items-center py-3 my-4 border-top">
        <div className="col-md-8 d-flex align-items-center">
          <span className="fs-6 mb-3 mb-md-0 text-muted">
            © 2026 LiteRev Legal · public routes served through a single React shell.
          </span>
        </div>
      </div>
    </footer>
  );
}

function PartnersSection() {
  return (
    <div className="container-fluid px-4 py-5 my-5">
      <h2 className="pb-2 border-bottom text-center">Partners</h2>
      <h3 className="text-center mb-5">We are part of a great community</h3>
      <div className="col-10 col-xl-8 mx-auto">
        <div className="row row-cols-1 row-cols-md-2 row-cols-lg-4 g-4 py-2">
          {PARTNERS.map((partner) => (
            <div className="col my-2" key={partner.name}>
              <a href={partner.url} rel="noreferrer" target="_blank">
                <div className="py-5 d-grid align-items-center h-100 overflow-hidden rounded-4 border bg-white shadow-sm react-shell__partner-card">
                  <img
                    alt={partner.name}
                    className="mx-auto react-shell__partner-logo"
                    src={staticAsset(partner.imagePath)}
                  />
                </div>
              </a>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function HomePage({ urls }) {
  return (
    <>
      <div className="d-flex justify-content-center align-items-center color-b react-shell__hero">
        <div className="container-md text-center">
          <span className="text-light logo-literev mb-4 d-block">
            Lite<span className="text-primary">Rev</span>
          </span>
          <a
            className="fs-3 btn btn-primary btn-lg px-4 me-md-2 mt-4 mb-5"
            href={urls.search}
            role="button"
          >
            Get Started
          </a>
          <div className="text-center text-light fs-2 fs-sm-3 fs-md-1 mt-5">
            <h1 className="mb-4 d-block display-4 lh-1">
              Smarter research. Better insights.
            </h1>
          </div>
        </div>
      </div>

      <div style={{ backgroundColor: "#f8f9fa" }}>
        <div className="container col-xxl-8 px-4 py-5">
          <div className="container-fluid py-5 text-center">
            <h2 className="display-5 fw-bold text-center">About</h2>
            <p className="col-md-10 text-start fs-4 mx-auto react-shell__lead">
              LiteRev Legal reduces legal research time by surfacing relationships
              between topics, decisions, and document clusters. The platform helps
              legal researchers move from Boolean search to clustering, refinement,
              and citation-backed question answering.
            </p>
            <a className="text-center btn btn-primary btn-lg" href={urls.company}>
              Learn more
            </a>
          </div>
        </div>
      </div>

      <div style={{ backgroundColor: "#e6f1f0" }}>
        <div className="container col-xxl-8 px-4 py-5">
          <div className="container-fluid py-5">
            <h2 className="display-5 fw-bold text-center">How it works</h2>
            <div className="col-md-12 justify-content-center">
              <img
                alt="LiteRev Legal workflow overview"
                className="img-fluid"
                src={staticAsset("images/about-image.png")}
              />
            </div>
          </div>
        </div>
      </div>

      <PartnersSection />
    </>
  );
}

function TeamPage() {
  return (
    <>
      <div className="d-flex justify-content-center align-items-center color-b react-shell__hero">
        <div className="container-md text-center">
          <span className="text-light logo-literev mb-4 d-block">
            Lite<span className="text-primary">Rev</span>
          </span>
          <div className="text-center text-light fs-2 fs-sm-3 fs-md-1 mt-5">
            <h1 className="mb-4 d-block display-4 lh-1">
              Meet the team behind LiteRev Legal.
            </h1>
          </div>
        </div>
      </div>

      <div className="container py-5 react-shell__team-section">
        <h2 className="display-5 fw-bold text-center">Meet the Team</h2>

        <div className="row justify-content-center align-items-center g-4 mb-5 pt-5">
          <div className="col-md-8 d-flex flex-column align-items-center">
            <img
              alt="LiteRev co-founders"
              className="img-fluid mb-3 react-shell__cofounders-image"
              src={staticAsset("images/team/co_founders.jpeg")}
            />
            <h5 className="text-center mt-3">Co-Founders</h5>
            <p className="text-muted text-center">CEO, CPO, and Chairman</p>
          </div>
        </div>

        <div className="row justify-content-center g-4 mb-5">
          {TEAM_MEMBERS.map((member) => (
            <div className="col-md-4 text-center" key={member.name}>
              <div className="card border-0 shadow-sm h-100 p-3">
                <img
                  alt={member.name}
                  className="card-img-top mx-auto mb-3 react-shell__team-image"
                  src={staticAsset(member.imagePath)}
                />
                <div className="card-body">
                  <h5>{member.name}</h5>
                  <p className="text-muted mb-0">{member.role}</p>
                </div>
              </div>
            </div>
          ))}
        </div>

        <h3 className="text-center mb-4 pt-5">With the participation of</h3>
      </div>

      <PartnersSection />
    </>
  );
}

function PlaceholderPage({ pageKey, urls }) {
  const copy = PLACEHOLDER_COPY[pageKey];

  return (
    <section className="container react-shell__placeholder-page py-5">
      <div className="row justify-content-center">
        <div className="col-lg-8">
          <div className="card shadow-sm border-0 react-shell__placeholder-card mt-5">
            <div className="card-body p-5 text-center">
              <span className="badge bg-light text-primary border mb-3">
                Stage 1 migration
              </span>
              <h1 className="display-5 fw-bold">{copy.heading}</h1>
              <p className="fs-4 text-muted mb-4">{copy.description}</p>
              <div className="d-flex gap-3 justify-content-center flex-wrap">
                <a className="btn btn-primary btn-lg" href={urls.home}>
                  Back to home
                </a>
                <a className="btn btn-outline-primary btn-lg" href={urls.search}>
                  Open search
                </a>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

function PublicLayout({ children, currentPage, shellConfig }) {
  return (
    <div className="react-shell bg-light min-vh-100">
      <Navigation
        currentPage={currentPage}
        urls={shellConfig.urls}
        user={shellConfig.user}
      />
      <main className="react-shell__content">{children}</main>
      <Footer />
    </div>
  );
}

function renderPage(currentPage, shellConfig) {
  switch (currentPage) {
    case "team":
      return <TeamPage />;
    case "product":
    case "company":
    case "blog":
      return (
        <PlaceholderPage pageKey={currentPage} urls={shellConfig.urls} />
      );
    case "home":
    default:
      return <HomePage urls={shellConfig.urls} />;
  }
}

function App({ shellContext = null }) {
  const shellConfig = useMemo(
    () => normalizeShellConfig(shellContext ?? readShellConfig()),
    [shellContext]
  );
  const currentPage = useResolvedPage(shellConfig);

  return (
    <PublicLayout currentPage={currentPage} shellConfig={shellConfig}>
      {renderPage(currentPage, shellConfig)}
    </PublicLayout>
  );
}

export default App;
