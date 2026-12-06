import { createFileRoute } from "@tanstack/react-router";
import { Inspector } from "@/features/inspector/inspector";

export const Route = createFileRoute("/me/$customer")({
  component: InspectorRoute,
});

function InspectorRoute() {
  const { customer } = Route.useParams();
  return <Inspector key={customer} customer={customer} />;
}
