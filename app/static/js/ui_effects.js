/* SkillProof Global UI Interactivity & Micro-Animations */
(function () {
    "use strict";

    // 1. Highlight active navigation link
    const currentPath = window.location.pathname;
    document.querySelectorAll("nav a[href]").forEach((link) => {
        try {
            const hrefPath = new URL(link.href, window.location.origin).pathname;
            if (hrefPath !== "/" && currentPath.startsWith(hrefPath)) {
                link.classList.add("nav-active");
            } else if (hrefPath === "/" && currentPath === "/") {
                link.classList.add("nav-active");
            }
        } catch (err) {
            // Ignore malformed URLs
        }
    });

    // 2. Responsive mobile menu drawer toggle
    const navToggle = document.getElementById("nav-toggle");
    const mobileNav = document.getElementById("mobile-nav");
    if (navToggle && mobileNav) {
        navToggle.addEventListener("click", () => {
            const isHidden = mobileNav.classList.toggle("hidden");
            navToggle.setAttribute("aria-expanded", String(!isHidden));
        });
    }

    // 3. Top scroll progress bar
    const progressBar = document.getElementById("scroll-progress-bar");
    if (progressBar) {
        const updateProgress = () => {
            const scrollTop = window.scrollY || document.documentElement.scrollTop;
            const docHeight = document.documentElement.scrollHeight - document.documentElement.clientHeight;
            const pct = docHeight > 0 ? Math.min(100, (scrollTop / docHeight) * 100) : 0;
            progressBar.style.width = `${pct}%`;
        };
        window.addEventListener("scroll", updateProgress, { passive: true });
        updateProgress();
    }

    // 4. Cursor spotlight hover glow on interactive cards
    document.querySelectorAll(".interactive-card").forEach((card) => {
        card.addEventListener("pointermove", (e) => {
            const rect = card.getBoundingClientRect();
            const x = ((e.clientX - rect.left) / rect.width) * 100;
            const y = ((e.clientY - rect.top) / rect.height) * 100;
            card.style.setProperty("--mx", `${x.toFixed(1)}%`);
            card.style.setProperty("--my", `${y.toFixed(1)}%`);
        });
    });

    // 5. Scroll & mount reveal with stagger
    const revealEls = Array.from(document.querySelectorAll(".reveal, [data-reveal]"));
    revealEls.forEach((el, idx) => {
        el.classList.add("reveal");
        el.style.transitionDelay = `${Math.min(idx % 6, 5) * 55}ms`;
    });

    if ("IntersectionObserver" in window && revealEls.length) {
        const observer = new IntersectionObserver(
            (entries) => {
                entries.forEach((entry) => {
                    if (entry.isIntersecting) {
                        entry.target.classList.add("is-visible");
                        observer.unobserve(entry.target);
                    }
                });
            },
            { threshold: 0.08 }
        );
        revealEls.forEach((el) => observer.observe(el));
    } else {
        revealEls.forEach((el) => el.classList.add("is-visible"));
    }

    // 6. Smooth KPI count-up animations
    const counters = document.querySelectorAll(".count-up[data-target]");
    const reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    counters.forEach((el) => {
        const rawTarget = parseFloat(el.dataset.target || "0");
        if (Number.isNaN(rawTarget)) return;
        const suffix = el.dataset.suffix || "";
        const decimals = (el.dataset.target || "").includes(".") ? 2 : 0;

        if (reduceMotion) {
            el.textContent = (decimals ? rawTarget.toFixed(decimals) : Math.round(rawTarget)) + suffix;
            return;
        }

        const duration = 680;
        const start = performance.now();
        function step(now) {
            const progress = Math.min(1, (now - start) / duration);
            const eased = 1 - Math.pow(1 - progress, 3);
            const value = rawTarget * eased;
            el.textContent = (decimals ? value.toFixed(decimals) : Math.round(value)) + suffix;
            if (progress < 1) {
                requestAnimationFrame(step);
            } else {
                el.textContent = (decimals ? rawTarget.toFixed(decimals) : Math.round(rawTarget)) + suffix;
            }
        }
        requestAnimationFrame(step);
    });

    // 7. Animated width progress bars
    requestAnimationFrame(() => {
        document.querySelectorAll("[data-progress-width]").forEach((bar) => {
            const target = bar.dataset.progressWidth || "0%";
            bar.style.width = target;
        });
    });

    // 8. Dismissible & auto-fading flash toast banners
    document.querySelectorAll(".flash-toast").forEach((box) => {
        let timer = setTimeout(() => {
            box.style.opacity = "0";
            box.style.transform = "translateX(12px)";
            setTimeout(() => box.remove(), 240);
        }, 5500);
        box.addEventListener("mouseenter", () => clearTimeout(timer));
        box.addEventListener("mouseleave", () => {
            timer = setTimeout(() => {
                box.style.opacity = "0";
                box.style.transform = "translateX(12px)";
                setTimeout(() => box.remove(), 240);
            }, 2500);
        });
        const closeBtn = box.querySelector("[data-flash-close]");
        if (closeBtn) {
            closeBtn.addEventListener("click", () => {
                clearTimeout(timer);
                box.style.opacity = "0";
                box.style.transform = "translateX(12px)";
                setTimeout(() => box.remove(), 220);
            });
        }
    });

    // 9. Prevent accidental double submits with subtle feedback
    document.querySelectorAll("form").forEach((form) => {
        form.addEventListener("submit", () => {
            const submitBtn = form.querySelector('button[type="submit"]:not([data-no-loading])');
            if (!submitBtn || submitBtn.disabled) return;
            // Skip logout / GET search forms / print helpers
            const method = (form.getAttribute("method") || "get").toLowerCase();
            if (method !== "post") return;
            if (form.dataset.submitting === "1") return;
            form.dataset.submitting = "1";
            setTimeout(() => {
                submitBtn.disabled = true;
                submitBtn.classList.add("opacity-75", "cursor-wait");
            }, 0);
        });
    });

    // 10. Quick-Jump Command Palette (Ctrl+K / Cmd+K)
    const palette = document.getElementById("cmd-palette");
    const cmdInput = document.getElementById("cmd-palette-input");
    const cmdList = document.getElementById("cmd-palette-list");
    const openBtns = document.querySelectorAll("[data-open-cmd]");
    if (palette && cmdInput && cmdList) {
        const items = Array.from(cmdList.querySelectorAll(".cmd-item"));
        let activeIdx = 0;

        const visibleItems = () => items.filter((el) => !el.classList.contains("hidden"));

        const syncHighlight = () => {
            const vis = visibleItems();
            if (activeIdx >= vis.length) activeIdx = 0;
            if (activeIdx < 0) activeIdx = Math.max(0, vis.length - 1);
            items.forEach((el) => el.classList.remove("is-active"));
            if (vis[activeIdx]) vis[activeIdx].classList.add("is-active");
        };

        const openPalette = () => {
            palette.classList.remove("hidden");
            cmdInput.value = "";
            items.forEach((el) => el.classList.remove("hidden"));
            activeIdx = 0;
            syncHighlight();
            setTimeout(() => cmdInput.focus(), 10);
        };

        const closePalette = () => {
            palette.classList.add("hidden");
        };

        openBtns.forEach((btn) => btn.addEventListener("click", openPalette));
        palette.addEventListener("click", (e) => {
            if (e.target === palette || e.target.dataset.closeCmd === "1") closePalette();
        });

        cmdInput.addEventListener("input", () => {
            const q = cmdInput.value.trim().toLowerCase();
            items.forEach((el) => {
                const hay = (el.dataset.keywords || el.textContent || "").toLowerCase();
                el.classList.toggle("hidden", Boolean(q) && !hay.includes(q));
            });
            activeIdx = 0;
            syncHighlight();
        });

        cmdInput.addEventListener("keydown", (e) => {
            const vis = visibleItems();
            if (e.key === "ArrowDown") {
                e.preventDefault();
                activeIdx += 1;
                syncHighlight();
            } else if (e.key === "ArrowUp") {
                e.preventDefault();
                activeIdx -= 1;
                syncHighlight();
            } else if (e.key === "Enter" && vis[activeIdx]) {
                e.preventDefault();
                window.location.href = vis[activeIdx].getAttribute("href");
            } else if (e.key === "Escape") {
                closePalette();
            }
        });

        document.addEventListener("keydown", (e) => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
                e.preventDefault();
                if (palette.classList.contains("hidden")) {
                    openPalette();
                } else {
                    closePalette();
                }
            } else if (e.key === "Escape" && !palette.classList.contains("hidden")) {
                closePalette();
            }
        });
    }
})();
