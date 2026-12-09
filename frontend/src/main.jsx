import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App.jsx";
import ErrorBoundary from "./components/ErrorBoundary.jsx";
import { warmUpBackend } from "./hooks/useGateway.js";

warmUpBackend();

createRoot(document.getElementById("root")).render(
	<StrictMode>
		<ErrorBoundary label="AeroBrief">
			<App />
		</ErrorBoundary>
	</StrictMode>,
);
