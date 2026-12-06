import { createFileRoute } from "@tanstack/react-router";
import { Inspector } from "@/features/inspector/inspector";
import { useTour } from "@/features/tour/tour-context";

export const Route = createFileRoute("/me/$customer")({
  component: InspectorRoute,
});

function InspectorRoute() {
  const { customer } = Route.useParams();
  const tour = useTour();
  const guided = tour?.search.tour === 4;
  return (
    <Inspector
      key={`${customer}:${guided}`}
      customer={customer}
      tourRestrict={
        guided ? (tour.search.autoplay ? "presenter" : "guided") : undefined
      }
    />
  );
}
