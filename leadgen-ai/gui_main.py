"""Tkinter GUI for the real-estate scraper.

This keeps the existing CLI intact and gives a simple windowed way to run the
CSV-driven scraper with friendly defaults.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from config.settings import Config

Config.ensure_directories()

from main import _default_real_estate_output_paths, run_real_estate_scrape


class QueueLogHandler(logging.Handler):
    """Send log records to the GUI thread."""

    def __init__(self, message_queue: queue.Queue[str]):
        super().__init__(level=logging.INFO)
        self.message_queue = message_queue
        self.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
            self.message_queue.put(message)
        except Exception:
            self.handleError(record)


class RealEstateGui(tk.Tk):
    """Simple Tkinter front end for the real-estate scraper."""

    def __init__(self) -> None:
        super().__init__()
        self.title("LeadGen AI - Real Estate Scraper")
        self.geometry("1080x760")
        self.minsize(960, 680)

        self.message_queue: queue.Queue[str] = queue.Queue()
        self.worker_thread: threading.Thread | None = None
        self.worker_running = False

        self._build_style()
        self._build_layout()
        self.after(120, self._poll_messages)

    def _build_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Header.TLabel", font=("Segoe UI", 15, "bold"))
        style.configure("SubHeader.TLabel", font=("Segoe UI", 10))
        style.configure("Section.TLabelframe", padding=12)
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))

    def _build_layout(self) -> None:
        root = ttk.Frame(self, padding=16)
        root.pack(fill="both", expand=True)

        header = ttk.Frame(root)
        header.pack(fill="x", pady=(0, 12))

        ttk.Label(header, text="LeadGen AI Real Estate Scraper", style="Header.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text="Pick a domain CSV, choose your extraction mode, and let the scraper write the listing and error files for you.",
            style="SubHeader.TLabel",
        ).pack(anchor="w", pady=(4, 0))

        form = ttk.Frame(root)
        form.pack(fill="x")

        left = ttk.LabelFrame(form, text="Scrape settings", style="Section.TLabelframe")
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))

        right = ttk.LabelFrame(form, text="Run output", style="Section.TLabelframe")
        right.pack(side="right", fill="both", expand=True, padx=(8, 0))

        self.input_csv_var = tk.StringVar(value=self._default_input_csv())
        self.listings_csv_var = tk.StringVar(value=_default_real_estate_output_paths()[0])
        self.errors_csv_var = tk.StringVar(value=_default_real_estate_output_paths()[1])
        self.domain_column_var = tk.StringVar(value="")
        self.max_workers_var = tk.StringVar(value="8")
        self.strategy_var = tk.StringVar(value="auto")
        self.status_var = tk.StringVar(value="Ready")

        self._add_path_row(left, "Input CSV", self.input_csv_var, self._browse_input_csv)
        self._add_path_row(left, "Listings CSV", self.listings_csv_var, self._browse_listings_csv)
        self._add_path_row(left, "Errors CSV", self.errors_csv_var, self._browse_errors_csv)
        self._add_entry_row(left, "Domain column", self.domain_column_var, "Leave blank if the file uses website, domain, url, or website_url")
        self._add_entry_row(left, "Max workers", self.max_workers_var, "Higher numbers run faster, but very large batches can be harder on slow sites")
        self._add_dropdown_row(left, "Engine", self.strategy_var, ["auto", "patterns", "playwright"], "Auto lets the scraper decide per site")

        button_row = ttk.Frame(left)
        button_row.pack(fill="x", pady=(10, 0))

        self.run_button = ttk.Button(button_row, text="Run scrape", style="Accent.TButton", command=self._start_scrape)
        self.run_button.pack(side="left")

        ttk.Button(button_row, text="Reset defaults", command=self._reset_defaults).pack(side="left", padx=(8, 0))
        ttk.Button(button_row, text="Open output folder", command=self._open_output_folder).pack(side="left", padx=(8, 0))
        ttk.Button(button_row, text="Clear log", command=self._clear_log).pack(side="left", padx=(8, 0))

        status_bar = ttk.Label(left, textvariable=self.status_var)
        status_bar.pack(fill="x", pady=(12, 0))

        self.log_box = scrolledtext.ScrolledText(right, wrap="word", height=24, font=("Consolas", 10))
        self.log_box.pack(fill="both", expand=True)
        self.log_box.insert("end", "Ready to run. Choose a CSV and press Run scrape.\n")
        self.log_box.configure(state="disabled")

        hint_box = ttk.LabelFrame(root, text="What happens next", style="Section.TLabelframe")
        hint_box.pack(fill="x", pady=(12, 0))

        hint_text = (
            "The scraper reads your domain list, checks each site, reuses shared patterns where possible, "
            "and writes two CSV files: one for listings and one for errors."
        )
        ttk.Label(hint_box, text=hint_text, wraplength=980, justify="left").pack(anchor="w")

    def _add_path_row(self, parent: ttk.Frame, label: str, variable: tk.StringVar, browse_command) -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=5)
        ttk.Label(row, text=label, width=14).pack(side="left")
        entry = ttk.Entry(row, textvariable=variable)
        entry.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse", command=browse_command).pack(side="left", padx=(8, 0))

    def _add_entry_row(self, parent: ttk.Frame, label: str, variable: tk.StringVar, help_text: str) -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=5)
        ttk.Label(row, text=label, width=14).pack(side="left")
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
        ttk.Label(parent, text=help_text, style="SubHeader.TLabel", wraplength=420, justify="left").pack(anchor="w", padx=(14, 0), pady=(0, 2))

    def _add_dropdown_row(self, parent: ttk.Frame, label: str, variable: tk.StringVar, values: list[str], help_text: str) -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=5)
        ttk.Label(row, text=label, width=14).pack(side="left")
        combo = ttk.Combobox(row, textvariable=variable, values=values, state="readonly")
        combo.pack(side="left", fill="x", expand=True)
        ttk.Label(parent, text=help_text, style="SubHeader.TLabel", wraplength=420, justify="left").pack(anchor="w", padx=(14, 0), pady=(0, 2))

    def _default_input_csv(self) -> str:
        sample = Path("Client") / "Test_case_realestate_scraping_50.csv"
        if sample.exists():
            return str(sample)
        return ""

    def _browse_input_csv(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose the domain CSV",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if path:
            self.input_csv_var.set(path)
            if not self.listings_csv_var.get():
                self.listings_csv_var.set(str(Config.OUTPUT_DIR / "real_estate_listings.csv"))
            if not self.errors_csv_var.get():
                self.errors_csv_var.set(str(Config.OUTPUT_DIR / "real_estate_errors.csv"))

    def _browse_listings_csv(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Choose where to save listings",
            defaultextension=".csv",
            initialdir=str(Config.OUTPUT_DIR),
            initialfile="real_estate_listings.csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if path:
            self.listings_csv_var.set(path)

    def _browse_errors_csv(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Choose where to save errors",
            defaultextension=".csv",
            initialdir=str(Config.OUTPUT_DIR),
            initialfile="real_estate_errors.csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if path:
            self.errors_csv_var.set(path)

    def _reset_defaults(self) -> None:
        self.input_csv_var.set(self._default_input_csv())
        listings_csv, errors_csv = _default_real_estate_output_paths()
        self.listings_csv_var.set(listings_csv)
        self.errors_csv_var.set(errors_csv)
        self.domain_column_var.set("")
        self.max_workers_var.set("8")
        self.strategy_var.set("auto")
        self.status_var.set("Ready")
        self._log("Reset fields to the default setup.")

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.insert("end", "Ready to run. Choose a CSV and press Run scrape.\n")
        self.log_box.configure(state="disabled")

    def _open_output_folder(self) -> None:
        path = str(Config.OUTPUT_DIR)
        try:
            os.startfile(path)
        except Exception as exc:
            messagebox.showerror("Could not open folder", str(exc))

    def _set_running(self, running: bool) -> None:
        self.worker_running = running
        state = "disabled" if running else "normal"
        self.run_button.configure(state=state)
        self.status_var.set("Scraping in progress..." if running else "Ready")

    def _start_scrape(self) -> None:
        if self.worker_running:
            return

        input_csv = self.input_csv_var.get().strip()
        if not input_csv:
            messagebox.showwarning("Missing input", "Choose a domain CSV first.")
            return
        if not Path(input_csv).exists():
            messagebox.showerror("Input file not found", f"The file does not exist:\n{input_csv}")
            return

        try:
            max_workers = int(self.max_workers_var.get().strip())
            if max_workers < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid worker count", "Max workers must be a positive whole number.")
            return

        domain_column = self.domain_column_var.get().strip() or None
        listings_csv = self.listings_csv_var.get().strip() or None
        errors_csv = self.errors_csv_var.get().strip() or None
        strategy = self.strategy_var.get().strip() or "auto"

        self._set_running(True)
        self._log(f"Starting scrape for {input_csv}")
        self._log(f"Engine: {strategy} | Workers: {max_workers}")
        if listings_csv:
            self._log(f"Listings will be saved to {listings_csv}")
        if errors_csv:
            self._log(f"Errors will be saved to {errors_csv}")

        self.worker_thread = threading.Thread(
            target=self._run_scrape_job,
            args=(input_csv, listings_csv, errors_csv, domain_column, max_workers, strategy),
            daemon=True,
        )
        self.worker_thread.start()

    def _run_scrape_job(
        self,
        input_csv: str,
        listings_csv: str | None,
        errors_csv: str | None,
        domain_column: str | None,
        max_workers: int,
        strategy: str,
    ) -> None:
        root_logger = logging.getLogger()
        handler = QueueLogHandler(self.message_queue)
        root_logger.addHandler(handler)
        try:
            summary = run_real_estate_scrape(
                input_csv=input_csv,
                listings_csv=listings_csv,
                errors_csv=errors_csv,
                domain_column=domain_column,
                max_workers=max_workers,
                strategy=strategy,
            )
            self.message_queue.put(
                f"Done | domains={summary.get('domains', 0)} listings={summary.get('listings', 0)} errors={summary.get('errors', 0)}"
            )
        except Exception as exc:
            self.message_queue.put(f"ERROR | {exc}")
        finally:
            root_logger.removeHandler(handler)
            self.message_queue.put("__JOB_FINISHED__")

    def _poll_messages(self) -> None:
        try:
            while True:
                message = self.message_queue.get_nowait()
                if message == "__JOB_FINISHED__":
                    self._set_running(False)
                    self._log("Run finished.")
                    continue
                self._log(message)
                if message.startswith("ERROR |"):
                    self.status_var.set("Run failed")
                    messagebox.showerror("Scrape failed", message.replace("ERROR |", "", 1).strip())
                elif message.startswith("Done |"):
                    self.status_var.set("Run complete")
                    messagebox.showinfo("Scrape complete", "The listings and error CSV files are ready.")
        except queue.Empty:
            pass
        self.after(120, self._poll_messages)

    def _log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")


def main() -> None:
    app = RealEstateGui()
    app.mainloop()


if __name__ == "__main__":
    main()
