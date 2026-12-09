import { Navigate, type RouteObject } from "react-router";

import { Layout } from "./components/Layout";
import { LegacyRedirect } from "./components/LegacyRedirect";
import { HistoryPage } from "./pages/HistoryPage";
import { ResultPage } from "./pages/ResultPage";

// The same hash addresses as the previous frontend (#/historia/2, #/wynik/12, ...), so
// stored links keep working. Screens not moved yet go to the previous frontend.
export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      // While only the history has moved, /beta/ opens it; later the strategy screen.
      { index: true, element: <Navigate to="/historia" replace /> },
      { path: "historia", element: <HistoryPage /> },
      { path: "historia/:page", element: <HistoryPage /> },
      { path: "wynik/:id", element: <ResultPage /> },
      { path: "*", element: <LegacyRedirect /> },
    ],
  },
];
