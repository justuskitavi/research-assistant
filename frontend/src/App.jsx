import { Navigate, Route, Routes } from "react-router-dom";
import { useTheme } from "./components/theme";
import Home from "./pages/Home";
import NotebookPage from "./pages/NotebookPage";

export default function App() {
  const [theme, toggleTheme] = useTheme();
  const shared = { theme, onToggleTheme: toggleTheme };
  return (
    <Routes>
      <Route path="/" element={<Home {...shared} />} />
      <Route path="/n/:id" element={<NotebookPage {...shared} />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}