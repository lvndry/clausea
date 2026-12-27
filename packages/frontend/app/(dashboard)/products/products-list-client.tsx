"use client";

import {
  ArrowLeft,
  ArrowRight,
  ArrowUpDown,
  CheckCircle2,
  Search,
  ShieldAlert,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import posthog from "posthog-js";

import { useEffect, useRef, useState } from "react";

import { triggerPipeline } from "@/app/actions/pipeline";
import { revalidateProduct } from "@/app/actions/products";
import { IndexForm } from "@/components/pipeline/index-form";
import { PipelineProgress } from "@/components/pipeline/pipeline-progress";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import type { Product } from "@/types";
import { useUser } from "@clerk/nextjs";
import { useAnalytics } from "@hooks/useAnalytics";
import { usePipelineJob } from "@hooks/usePipelineJob";

// Survives client-side navigation/pagination so we never refetch a resolved logo.
const logoCache = new Map<string, string | null>();

function ProductCard({
  product,
  index,
  onClick,
}: {
  product: Product;
  index: number;
  onClick: () => void;
}) {
  const [logo, setLogo] = useState<string | null>(
    () => product.logo || logoCache.get(product.slug) || null,
  );
  const [isLoadingLogo, setIsLoadingLogo] = useState(false);
  const [hasTriedLoading, setHasTriedLoading] = useState(false);

  // Eager + staggered (batches of 5) so logos load ahead of scroll, not on intersection.
  useEffect(() => {
    if (hasTriedLoading || logo) return;
    // Hit is already applied via the useState initializer; this skips a known miss too.
    if (logoCache.has(product.slug)) return;

    const BATCH_SIZE = 5;
    const BATCH_DELAY_MS = 250;
    const delay = Math.floor(index / BATCH_SIZE) * BATCH_DELAY_MS;

    let cancelled = false;
    const timer = setTimeout(() => {
      setHasTriedLoading(true);
      setIsLoadingLogo(true);

      const params = new URLSearchParams({ slug: product.slug });
      fetch(`/api/products/logos?${params.toString()}`)
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          const resolved: string | null = data?.logo ?? null;
          logoCache.set(product.slug, resolved);
          if (!cancelled && resolved) setLogo(resolved);
        })
        .catch((err) => {
          console.warn(`Failed to fetch logo for ${product.name}:`, err);
        })
        .finally(() => {
          if (!cancelled) setIsLoadingLogo(false);
        });
    }, delay);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [product.slug, product.name, logo, hasTriedLoading, index]);

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, delay: index * 0.03 }}
      className="group focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground"
      role="button"
      tabIndex={0}
      aria-label={`View analysis for ${product.name}`}
      onClick={onClick}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onClick();
        }
      }}
    >
      <div className="border border-border bg-background p-6 sm:p-8 relative overflow-hidden transition-colors hover:border-foreground/30 cursor-pointer h-full flex flex-col gap-6">
        <div className="flex items-start justify-between">
          <div className="w-12 h-12 flex items-center justify-center border border-border bg-muted/5 shrink-0">
            {isLoadingLogo ? (
              <div className="w-6 h-6 border-b-2 border-foreground rounded-full animate-spin" />
            ) : logo ? (
              <img
                src={logo}
                alt={`${product.name} logo`}
                className="w-full h-full object-contain p-2"
                loading="eager"
              />
            ) : (
              <span className="text-[10px] font-bold text-muted-foreground">
                {product.name.substring(0, 2).toUpperCase()}
              </span>
            )}
          </div>
          <div className="text-[8px] font-bold uppercase tracking-[0.2em] text-muted-foreground opacity-0 group-hover:opacity-100 transition-opacity cursor-pointer">
            View Analysis
          </div>
        </div>

        <div className="space-y-4 grow">
          <h3 className="font-display font-medium text-2xl text-foreground">
            {product.name}
          </h3>
          {product.description && (
            <p className="text-sm text-muted-foreground line-clamp-2 leading-relaxed font-serif italic">
              &ldquo;{product.description}&rdquo;
            </p>
          )}
        </div>

        <div className="pt-6 border-t border-border mt-auto flex items-center justify-between gap-4">
          <div className="flex flex-wrap gap-2">
            {product.categories?.slice(0, 3).map((cat) => (
              <span
                key={cat}
                className="text-[8px] font-bold uppercase tracking-widest text-muted-foreground px-2 py-0.5 border border-border bg-muted/5 whitespace-nowrap"
              >
                {cat}
              </span>
            ))}
            {(!product.categories || product.categories.length === 0) && (
              <span className="text-[10px] font-bold uppercase tracking-widest text-muted-foreground">
                General Service
              </span>
            )}
          </div>
          <ArrowRight className="h-4 w-4 text-muted-foreground group-hover:text-foreground group-hover:translate-x-1 transition-all shrink-0" />
        </div>
      </div>
    </motion.div>
  );
}

export interface ProductsPage {
  items: Product[];
  total: number;
  page: number;
  pages: number;
}

export function ProductsListClient({
  initialData,
  initialFetchError = null,
}: {
  initialData: ProductsPage;
  initialFetchError?: string | null;
}) {
  const { user } = useUser();
  const router = useRouter();
  const searchParams = useSearchParams();

  const { trackUserJourney, trackPageView } = useAnalytics();

  const [pageData, setPageData] = useState<ProductsPage>(initialData);
  const isFirstFetch = useRef(true);
  const [refetchOnMount] = useState(
    initialData.total === 0 || Boolean(initialFetchError),
  );
  const [loading, setLoading] = useState(refetchOnMount);
  const [initialLoad, setInitialLoad] = useState(refetchOnMount);
  const [error, setError] = useState<string | null>(
    refetchOnMount ? null : initialFetchError,
  );
  const [searchTerm, setSearchTerm] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");

  const pageParam = searchParams.get("page");
  const currentPage = pageParam ? parseInt(pageParam) : 1;

  // Pipeline state
  const [isSubmitting, setIsSubmitting] = useState(false);
  const {
    jobId: activeJobId,
    setJobId: setActiveJobId,
    clearJobId: clearActiveJobId,
  } = usePipelineJob();
  const [alreadyIndexed, setAlreadyIndexed] = useState<{
    slug: string;
    name: string;
  } | null>(null);

  useEffect(() => {
    trackPageView("products");
  }, [trackPageView]);

  // Debounce search — 300 ms
  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(searchTerm), 300);
    return () => clearTimeout(t);
  }, [searchTerm]);

  // Reset to page 1 when search changes
  const prevSearch = useRef(debouncedSearch);
  useEffect(() => {
    if (prevSearch.current !== debouncedSearch) {
      prevSearch.current = debouncedSearch;
      if (currentPage !== 1) {
        const params = new URLSearchParams(searchParams.toString());
        params.set("page", "1");
        router.replace(`/products?${params.toString()}`, { scroll: false });
      }
    }
  }, [debouncedSearch, currentPage, searchParams, router]);

  // Fetch when page/search changes. Skip the first run when SSR already returned data;
  // refetch on mount when the catalog is empty or SSR failed (client auth may recover).
  useEffect(() => {
    if (isFirstFetch.current) {
      isFirstFetch.current = false;
      if (!refetchOnMount) return;
    }
    const controller = new AbortController();
    async function fetchProducts() {
      try {
        setLoading(true);
        const params = new URLSearchParams({
          page: String(currentPage),
          limit: "20",
        });
        if (debouncedSearch) params.set("search", debouncedSearch);
        const response = await fetch(`/api/products?${params.toString()}`, {
          signal: controller.signal,
        });
        if (!response.ok) throw new Error("Failed to fetch products");
        const data: ProductsPage = await response.json();
        setPageData(data);
        setError(null);
        if (debouncedSearch.trim()) {
          trackUserJourney.productSearched(debouncedSearch, data.total);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        console.error("Error fetching products:", err);
        setError(
          err instanceof Error ? err.message : "Failed to fetch products",
        );
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          setInitialLoad(false);
        }
      }
    }
    fetchProducts();
    return () => controller.abort();
  }, [currentPage, debouncedSearch, refetchOnMount, trackUserJourney]);

  const paginatedProducts = pageData.items;
  const totalPages = pageData.pages;

  const setPage = (page: number) => {
    const params = new URLSearchParams(searchParams.toString());
    params.set("page", page.toString());
    router.push(`/products?${params.toString()}`);
  };

  async function handlePipelineSubmit(url: string) {
    setIsSubmitting(true);
    setAlreadyIndexed(null);
    try {
      const data = await triggerPipeline(url);

      if (data.already_indexed) {
        setAlreadyIndexed({ slug: data.product_slug, name: data.product_name });
        return;
      }

      setActiveJobId(data.job_id);
      posthog.capture("pipeline_started", {
        url,
        product_slug: data.product_slug,
        job_id: data.job_id,
      });
    } catch (err) {
      console.error("Pipeline submit error:", err);
      setError(err instanceof Error ? err.message : "Failed to start analysis");
    } finally {
      setIsSubmitting(false);
    }
  }

  function handlePipelineComplete(productSlug: string) {
    posthog.capture("pipeline_completed", { product_slug: productSlug });
    clearActiveJobId();
    void revalidateProduct(productSlug);
    // Optionally auto-navigate after a brief delay
    setTimeout(() => {
      router.push(`/products/${productSlug}`);
    }, 1500);
  }

  function handlePipelineDismiss() {
    clearActiveJobId();
  }

  function handleProductClick(product: Product) {
    trackUserJourney.productViewed(product.slug, product.name);
    router.push(`/products/${product.slug}`);
  }

  if (initialLoad) {
    return (
      <div className="space-y-12">
        <div className="space-y-4">
          <Skeleton className="h-10 w-64 rounded-none" />
          <Skeleton className="h-4 w-full max-w-2xl rounded-none" />
        </div>
        <Skeleton className="h-16 w-full rounded-none" />
        <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
          {[...Array(6)].map((_, i) => (
            <Skeleton key={i} className="h-64 rounded-none" />
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex items-center justify-center min-h-[60vh]">
        <motion.div
          initial={{ opacity: 0, scale: 0.95 }}
          animate={{ opacity: 1, scale: 1 }}
          className="text-center space-y-4 max-w-md mx-auto p-6"
        >
          <div className="w-16 h-16 rounded-xl bg-destructive/10 flex items-center justify-center mx-auto">
            <ShieldAlert className="h-8 w-8 text-destructive" />
          </div>
          <div className="space-y-2">
            <h2 className="text-xl font-bold font-display text-foreground">
              Error Loading Products
            </h2>
            <p className="text-muted-foreground">{error}</p>
          </div>
          <Button
            onClick={() => window.location.reload()}
            className="rounded-lg"
          >
            Try Again
          </Button>
        </motion.div>
      </div>
    );
  }

  return (
    <div className="flex flex-col space-y-12">
      {/* Header */}
      <div className="space-y-6">
        <div className="flex items-center gap-4">
          <div>
            <h1 className="text-4xl md:text-5xl font-display font-medium text-foreground tracking-tight">
              Service Intelligence
            </h1>
          </div>
        </div>
        <p className="text-muted-foreground text-sm uppercase tracking-widest font-medium max-w-2xl leading-relaxed">
          Know what you&apos;re agreeing to. AI breaks down the privacy policy
          and terms behind every service you use.
        </p>
      </div>

      {/* URL Submission - DeepWiki style */}
      <IndexForm onSubmit={handlePipelineSubmit} isSubmitting={isSubmitting} />

      {/* Already-indexed banner */}
      {alreadyIndexed && (
        <motion.div
          initial={{ opacity: 0, y: -8 }}
          animate={{ opacity: 1, y: 0 }}
        >
          <div className="border border-risk-low/20 bg-risk-low/5 p-4 flex items-center justify-between gap-6">
            <div className="flex items-center gap-3">
              <CheckCircle2 className="h-4 w-4 text-risk-low" strokeWidth={2} />
              <p className="text-[10px] uppercase tracking-widest font-bold text-risk-low">
                Analysis available: {alreadyIndexed.name}
              </p>
            </div>
            <div className="flex gap-4 items-center">
              <Link href={`/products/${alreadyIndexed.slug}`}>
                <Button
                  size="sm"
                  variant="ghost"
                  className="rounded-none h-8 px-0 text-[10px] uppercase tracking-widest font-bold text-risk-low hover:bg-transparent hover:text-risk-low/70"
                >
                  View analysis
                </Button>
              </Link>
              <Button
                size="sm"
                variant="ghost"
                className="rounded-none h-8 px-0 text-[10px] uppercase tracking-widest font-bold text-muted-foreground hover:bg-transparent hover:text-foreground"
                onClick={() => setAlreadyIndexed(null)}
              >
                Dismiss
              </Button>
            </div>
          </div>
        </motion.div>
      )}

      {/* Pipeline Progress */}
      {activeJobId && (
        <PipelineProgress
          key={activeJobId}
          jobId={activeJobId}
          onComplete={handlePipelineComplete}
          onDismiss={handlePipelineDismiss}
        />
      )}

      {/* Search & Filter */}
      <div className="border border-border bg-background flex flex-col md:flex-row divide-y md:divide-y-0 md:divide-x divide-border">
        <div className="relative flex-1 p-4">
          <Search
            className="absolute left-8 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground/40"
            strokeWidth={1.5}
          />
          <Input
            placeholder="Search services..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="pl-12 h-10 border-none bg-transparent focus-visible:ring-0 text-sm uppercase tracking-widest font-medium placeholder:text-muted-foreground/30 rounded-none shadow-none"
          />
        </div>

        <div className="flex items-center p-2 bg-muted/5">
          <div className="flex items-center px-6 gap-3 text-[10px] font-bold uppercase tracking-widest text-muted-foreground">
            <ArrowUpDown
              className="h-4 w-4 text-foreground/40"
              strokeWidth={1.5}
            />
            <span>Name (A–Z)</span>
          </div>

          <div className="h-6 w-px bg-border mx-2" />

          <div className="px-6 text-[10px] font-bold uppercase tracking-widest text-muted-foreground">
            {pageData.total} Services
          </div>
        </div>
      </div>

      <div
        className={cn(
          "transition-opacity duration-150",
          loading && "opacity-40 pointer-events-none",
        )}
        aria-busy={loading}
      >
        <AnimatePresence mode="popLayout">
          {paginatedProducts.length === 0 ? (
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              className="flex flex-col items-center justify-center py-32 text-center"
            >
              <div className="w-16 h-16 border border-border flex items-center justify-center mb-6">
                <Search className="h-6 w-6 text-muted-foreground/20" />
              </div>
              <div className="space-y-2">
                <h3 className="text-sm font-bold uppercase tracking-[0.2em] text-foreground">
                  Not analyzed yet
                </h3>
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground max-w-sm mx-auto">
                  Paste a URL above and we&apos;ll break this service down for
                  you.
                </p>
              </div>
            </motion.div>
          ) : (
            <div className="space-y-12">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
                {paginatedProducts.map((product, index) => (
                  <ProductCard
                    key={product.id}
                    product={product}
                    index={index}
                    onClick={() => handleProductClick(product)}
                  />
                ))}
              </div>

              {/* Pagination */}
              {totalPages > 1 && (
                <div className="pt-12 border-t border-border flex items-center justify-between">
                  <Button
                    variant="ghost"
                    disabled={currentPage === 1}
                    onClick={() => setPage(currentPage - 1)}
                    className="rounded-none text-[10px] uppercase tracking-widest font-bold gap-3 px-0 hover:bg-transparent hover:text-foreground/70 cursor-pointer"
                  >
                    <ArrowLeft className="h-4 w-4" />
                    Previous
                  </Button>

                  <div className="flex gap-4">
                    {[...Array(totalPages)].map((_, i) => (
                      <button
                        key={i + 1}
                        onClick={() => setPage(i + 1)}
                        className={cn(
                          "text-[10px] font-bold uppercase tracking-widest transition-colors",
                          currentPage === i + 1
                            ? "text-foreground underline underline-offset-8"
                            : "text-muted-foreground hover:text-foreground cursor-pointer",
                        )}
                      >
                        {i + 1}
                      </button>
                    ))}
                  </div>

                  <Button
                    variant="ghost"
                    disabled={currentPage === totalPages}
                    onClick={() => setPage(currentPage + 1)}
                    className="rounded-none text-[10px] uppercase tracking-widest font-bold gap-3 px-0 hover:bg-transparent hover:text-foreground/70 cursor-pointer"
                  >
                    Next
                    <ArrowRight className="h-4 w-4" />
                  </Button>
                </div>
              )}
            </div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}
