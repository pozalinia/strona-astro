document.addEventListener("click", function(e) {
			var link = e.target.closest("[data-lightbox]");
			if (!link) return;
			e.preventDefault();
			var box = document.createElement("div");
			box.className = "patronat-lightbox";
			if (!/^https?:$/.test(link.protocol)) return; // bez javascript:, data: itp.
				var img = document.createElement("img"); // nie innerHTML: adres z arkusza nie może trafić do kodu HTML
				img.src = link.href;
				img.alt = "";
				box.appendChild(img);
			box.addEventListener("click", function() {
				box.remove();
			});
			document.addEventListener("keydown", function esc(ev) {
				if (ev.key === "Escape") {
					box.remove();
					document.removeEventListener("keydown", esc);
				}
			});
			document.body.appendChild(box);
		});

(function () {
  function initRozwin() {
    document.querySelectorAll(".patronat-opis").forEach(function (opis) {
      if (opis.dataset.rozwinInit) return; // nie dubluj przy ponownym wywołaniu
      opis.dataset.rozwinInit = "1";

      function przytnij() {
        opis.style.display = "-webkit-box";
        opis.style.webkitBoxOrient = "vertical";
        opis.style.webkitLineClamp = "5";
        opis.style.overflow = "hidden";
      }
      function rozwin() {
        opis.style.display = "";
        opis.style.webkitBoxOrient = "";
        opis.style.webkitLineClamp = "";
        opis.style.overflow = "";
      }

      przytnij();
      if (opis.scrollHeight <= opis.clientHeight + 2) {
        rozwin(); // krótki opis - zostaje jak był
        return;
      }

      var btn = document.createElement("button");
      btn.className = "patronat-rozwin";
      btn.textContent = "Rozwiń";
      btn.setAttribute("aria-expanded", "false");
      var zwiniety = true;
      btn.addEventListener("click", function () {
        zwiniety = !zwiniety;
        if (zwiniety) { przytnij(); } else { rozwin(); }
        btn.textContent = zwiniety ? "Rozwiń" : "Zwiń";
        btn.setAttribute("aria-expanded", String(!zwiniety));
      });
      opis.insertAdjacentElement("afterend", btn);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initRozwin);
  } else {
    initRozwin(); // strona już załadowana - działaj od razu
  }
})();
