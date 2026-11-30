"""Les données livrées avec le paquet.

Ce test est la seule chose qui empêche une faute de frappe dans un TOML de
n'être découverte que sur la console du propriétaire.
"""
import fnmatch
import importlib.resources
import pathlib
import re
import subprocess
import tomllib

import pytest

from retro import cli, install, launcher, manifest, profiles

RACINE = pathlib.Path(__file__).parent.parent

# Les données vivent DANS le paquet, et ce test les atteint comme le code les
# atteint : par importlib.resources. Les localiser depuis la racine du dépôt
# laissait passer le défaut qui rendait « retro scan » inutilisable sur un
# wheel installé — les fichiers étaient bien versionnés, simplement pas là où
# le paquet installé allait les chercher.
DONNEES = pathlib.Path(str(importlib.resources.files("retro"))) / "data"
CORE = DONNEES / "manifests" / "core.toml"
PROFILS = DONNEES / "profiles"

# Aucun fichier versionné ne référence de nom d'émulateur au statut contesté :
# le dépôt est public et sa politique l'exclut. Cette liste est le garde-fou
# automatique. Les forks du projet fermé en 2024 y figurent aussi : le nom
# change, le statut non.
INTERDITS = ("ryujinx", "yuzu", "citron", "sudachi", "switch", "ryubing",
             "suyu", "torzu", "uzuy", "eden", "kefir", "strato", "skyline")

# Les émulateurs QUE LE MANIFESTE CONNAÎT SANS LES ÉPINGLER. Leur empreinte
# est vide, ce qui veut dire « pas encore relevée » : `acquire` les refuse
# avant de télécharger quoi que ce soit, et `retro scan` ignore puis SIGNALE
# leurs systèmes, faute d'émulateur installé.
#
# C'est une réponse, pas un oubli : une empreinte inventée passerait la revue
# et casserait à l'installation, sur la console, sans que rien n'explique
# pourquoi. La liste est gelée par test_le_garde_fou_ne_se_raccourcit_pas —
# en allonger une est un acte explicite, qui se voit en revue.
#
# Empty since 2026-11-30: vita3k, its only member, is pinned to a tagged CI
# build (see core.toml). The tests that iterate over it stay, for the day an
# entry is declared unpinned again; the refusal itself is exercised on
# fixtures in tests/test_install_unpinned.py.
EMPREINTES_A_RELEVER = frozenset()

# Les documents qui ÉNONCENT la politique doivent pouvoir nommer ce qu'ils
# excluent : sans cela, la raison de l'exclusion n'est écrite nulle part. Ce
# sont les seules exemptions, nominatives, et gelées par
# test_le_garde_fou_ne_se_raccourcit_pas : en ajouter une se voit en revue,
# contrairement à retirer discrètement un nom d'INTERDITS.
EXEMPTES = frozenset({
    "tests/test_donnees.py",
    "docs/superpowers/specs/2026-08-26-retro-console-design.md",
    "docs/superpowers/plans/2026-08-26-emulateurs-sous-projet-a.md",
})

# Un gabarit launch est une ligne de commande Windows : des jetons séparés par
# des espaces, ceux qui portent un chemin étant guillemetés.
_JETON = re.compile(r'"([^"]*)"|(\S+)')


def _jetons(gabarit: str) -> list[str]:
    return [guillemete or nu for guillemete, nu in _JETON.findall(gabarit)]


def _est_sous(chemin: pathlib.PureWindowsPath,
              dossier: pathlib.PureWindowsPath) -> bool:
    return chemin.parts[:len(dossier.parts)] == dossier.parts


def test_le_manifeste_noyau_se_charge():
    m = manifest.load_manifest(CORE)
    assert m, "le manifeste noyau est vide"


def test_les_profils_se_chargent():
    p = profiles.load_profiles(PROFILS)
    assert p


def test_les_donnees_vivent_dans_le_paquet():
    """Un wheel installé ne voit que ce qui est DANS le paquet.

    Mesuré : avec les données à la racine du dépôt et data-files, un wheel
    installé dans un venv neuf faisait pointer DEFAULT_MANIFEST sur
    site-packages/manifests/core.toml, qui n'existe pas — « retro scan » et
    « retro install » étaient inutilisables. Le mode éditable, où __file__
    reste dans le dépôt, masquait entièrement le défaut.
    """
    paquet = pathlib.Path(str(importlib.resources.files("retro")))
    assert CORE.is_file(), f"manifeste noyau absent du paquet : {CORE}"
    assert sorted(f.name for f in PROFILS.glob("*.toml")), "aucun profil livré"
    # Et le code doit les chercher là, pas ailleurs.
    assert cli.DEFAULT_MANIFEST == CORE
    assert cli.DEFAULT_PROFILES == PROFILS
    assert paquet in cli.DEFAULT_MANIFEST.parents, (
        f"{cli.DEFAULT_MANIFEST} est hors du paquet {paquet}"
    )


def test_chaque_fichier_de_donnees_est_emporte_par_le_wheel():
    """Vivre dans l'arbre ne suffit pas : sans package-data, setuptools laisse
    les .toml derrière lui et l'installation retombe sur le défaut d'origine.
    """
    conf = tomllib.loads((RACINE / "pyproject.toml").read_text(encoding="utf-8"))
    motifs = conf["tool"]["setuptools"]["package-data"]["retro"]
    paquet = RACINE / "retro"
    oublies = [
        str(f.relative_to(paquet))
        for f in sorted((paquet / "data").rglob("*")) if f.is_file()
        if not any(fnmatch.fnmatch(str(f.relative_to(paquet)), m) for m in motifs)
    ]
    assert oublies == [], f"données hors de package-data : {oublies}"


def test_chaque_emulateur_a_son_profil():
    """Un émulateur sans profil s'installe et ne lance jamais rien."""
    m = manifest.load_manifest(CORE)
    p = profiles.load_profiles(PROFILS)
    orphelins = [e.key for e in m.values() if e.profile not in p]
    assert orphelins == [], f"émulateurs sans profil : {orphelins}"


def test_chaque_profil_a_son_emulateur():
    """Un profil sans émulateur déclare des systèmes que rien ne peut lancer."""
    m = manifest.load_manifest(CORE)
    utilises = {e.profile for e in m.values()}
    p = profiles.load_profiles(PROFILS)
    orphelins = sorted(set(p) - utilises)
    assert orphelins == [], f"profils sans émulateur au manifeste : {orphelins}"


def test_les_empreintes_ont_la_bonne_forme():
    """Un sha256 tronqué ou remplacé par un espace réservé ne protège de rien.

    Les archives supplémentaires sont vérifiées de la même façon : celle qui
    porte les cores de RetroArch pèse plus que l'archive principale, et une
    empreinte fantaisiste y serait tout aussi aveugle.
    """
    for e in manifest.load_manifest(CORE).values():
        if e.key in EMPREINTES_A_RELEVER:
            # Non épinglé, et il le DIT : l'empreinte est vide, la version
            # aussi. Les deux se relèvent ensemble, sur la même archive.
            assert e.sha256 == "", (
                f"{e.key} est déclaré à relever mais porte une empreinte : "
                "la retirer de EMPREINTES_A_RELEVER"
            )
            assert e.version == "", (
                f"{e.key} : empreinte à relever mais version épinglée. Les "
                "deux décrivent la MÊME archive et se relèvent ensemble — une "
                "version sans empreinte laisserait croire à un pinning."
            )
            continue
        for quoi, sha in [(e.key, e.sha256)] + [
            (f"{e.key} parts[{i}]", p.sha256) for i, p in enumerate(e.parts)
        ]:
            assert len(sha) == 64, f"{quoi} : sha256 de {len(sha)} caractères"
            assert all(c in "0123456789abcdef" for c in sha.lower()), quoi


def test_une_entree_non_epinglee_ne_s_installe_pas():
    """Le refus est mesuré sur le manifeste LIVRÉ, pas sur une fixture.

    C'est la garantie qui rend l'entrée acceptable dans un dépôt public : un
    binaire que rien ne vérifie ne s'installe pas, et rien n'est téléchargé.
    """
    from retro import acquire

    m = manifest.load_manifest(CORE)
    assert EMPREINTES_A_RELEVER <= set(m), (
        f"EMPREINTES_A_RELEVER nomme des clés absentes du manifeste : "
        f"{sorted(EMPREINTES_A_RELEVER - set(m))}"
    )
    for cle in sorted(EMPREINTES_A_RELEVER):
        appels = []
        with pytest.raises(acquire.AcquireError) as exc:
            acquire.acquire(m[cle], pathlib.Path("/nexiste/pas"),
                            fetch=lambda u: appels.append(u) or b"")
        assert appels == [], f"{cle} : l'archive a été téléchargée"
        assert "empreinte" in str(exc.value).lower()


def test_une_entree_non_epinglee_dit_dans_le_manifeste_ce_qui_manque():
    """Une empreinte vide sans un mot se lit comme une faute de frappe.

    Le commentaire qui précède l'entrée doit dire ce qui manque et comment le
    relever — sinon le prochain lecteur la « corrige » en recopiant une
    empreinte trouvée sur une page, ce que ce manifeste s'interdit.
    """
    lignes = CORE.read_text(encoding="utf-8").splitlines()
    for cle in sorted(EMPREINTES_A_RELEVER):
        entete = f"[emulator.{cle}]"
        i = next((n for n, l in enumerate(lignes) if l.strip() == entete), None)
        assert i is not None, f"{entete} absent du manifeste noyau"
        commentaire = []
        n = i - 1
        while n >= 0 and lignes[n].lstrip().startswith("#"):
            commentaire.append(lignes[n])
            n -= 1
        texte = "\n".join(commentaire).lower()
        assert "relev" in texte, (
            f"{entete} : le commentaire qui la précède ne dit pas que "
            "l'empreinte reste à relever, ni comment"
        )


def test_every_url_pins_its_version():
    """A pinned checksum on a rolling URL expires with the next build.

    Vita3K's own release is the rolling "continuous" tag, whose
    windows-latest.zip is rewritten by every CI build; DuckStation and xemu
    republish under "latest" and "nightly" too. The checksum check would
    catch the rewrite, but only on the console, as a failed install. So the
    URL itself must name the version the manifest declares, and no
    known rolling tag.
    """
    rolling = ("continuous", "latest", "nightly")
    for e in manifest.load_manifest(CORE).values():
        if e.key in EMPREINTES_A_RELEVER:
            continue
        assert e.version.strip(), f"{e.key}: empty version"
        for what, url in [(e.key, e.url)] + [
                (f"{e.key} parts[{i}]", p.url) for i, p in enumerate(e.parts)]:
            assert e.version in url, (
                f"{what}: URL {url} does not carry version {e.version}")
            assert not any(r in url.lower() for r in rolling), (
                f"{what}: URL {url} points at a rolling tag")


def test_les_url_sont_en_https():
    for e in manifest.load_manifest(CORE).values():
        assert e.url.startswith("https://"), f"{e.key} : {e.url}"
        for i, p in enumerate(e.parts):
            assert p.url.startswith("https://"), f"{e.key} parts[{i}] : {p.url}"


def test_les_gabarits_launch_suivent_la_structure_de_l_archive():
    """Les chemins d'un gabarit sont relatifs au dossier d'installation.

    Rien ne les reliait à l'archive : retirer le préfixe « RetroArch-Win64\\ »
    des neuf gabarits, ou viser un core qui n'en est pas un, laissait les tests
    de données verts — et le raccourci Steam échouait en silence sur la
    console. La règle est déduite du profil lui-même (le dossier racine de son
    exe), donc elle vaut pour tout profil futur, RetroArch ou non ; un profil
    sans « -L », comme Dolphin, n'a simplement rien à vérifier de ce côté.

    Ce que ce test NE prouve pas : que le core existe dans l'archive. Le
    vérifier exigerait de télécharger 200 Mo, et aucun test d'ici ne touche au
    réseau.
    """
    for pid, p in profiles.load_profiles(PROFILS).items():
        dossier = pathlib.PureWindowsPath(p.exe).parent
        for s in p.systems:
            jetons = _jetons(s.launch)
            for j in jetons:
                if "\\" not in j:
                    continue
                assert _est_sous(pathlib.PureWindowsPath(j), dossier), (
                    f"{pid}/{s.id} : « {j} » ne part pas de « {dossier} », le "
                    f"dossier racine de exe = « {p.exe} »"
                )
            for i, j in enumerate(jetons):
                if j != "-L":
                    continue
                assert i + 1 < len(jetons), f"{pid}/{s.id} : -L sans argument"
                core = pathlib.PureWindowsPath(jetons[i + 1])
                assert _est_sous(core, dossier / "cores"), (
                    f"{pid}/{s.id} : le core « {jetons[i + 1]} » n'est pas dans "
                    f"« {dossier / 'cores'} »"
                )
                assert core.name.endswith("_libretro.dll"), (
                    f"{pid}/{s.id} : « {core.name} » n'est pas un core libretro"
                )


def test_le_garde_fou_ne_se_raccourcit_pas():
    """Sans cette assertion, retirer un nom d'INTERDITS — ou ajouter une
    exemption — suffisait à faire taire le garde-fou sans qu'aucun test ne le
    remarque. La liste est donc gelée : la modifier est un acte explicite."""
    assert set(INTERDITS) == {
        "ryujinx", "yuzu", "citron", "sudachi", "switch", "ryubing",
        "suyu", "torzu", "uzuy", "eden", "kefir", "strato", "skyline",
    }
    assert EMPREINTES_A_RELEVER == frozenset()
    assert EXEMPTES == {
        "tests/test_donnees.py",
        "docs/superpowers/specs/2026-08-26-retro-console-design.md",
        "docs/superpowers/plans/2026-08-26-emulateurs-sous-projet-a.md",
    }
    # Dette D10 : cette quatrieme liste exempte un profil de dire ou en est sa
    # vibration. Elle etait la seule des quatre a ne pas etre gelee, et le
    # raisonnement de la docstring ci-dessus valait pourtant mot pour mot :
    # mesure le 2026-08-29, y reinscrire un profil laissait la suite ENTIEREMENT
    # verte. Elle est vide, et le redevenir doit rester un acte explicite.
    assert SANS_NOTE_DE_VIBRATION == frozenset()


def test_aucun_emulateur_au_statut_conteste():
    """Le dépôt est public. Cette politique est écrite dans la spec ; ce test
    est ce qui l'applique, plutôt que la vigilance d'un relecteur.

    La portée est TOUT le versionné : le README, retro/*.py et docs/ sont
    aussi publics que manifests/ et profiles/, et n'étaient vus par rien.
    """
    # La portée est déduite de git, pas d'une liste tenue à la main : un
    # fichier ajouté au dépôt entre d'office dans le champ du garde-fou.
    try:
        sortie = subprocess.run(["git", "ls-files", "-z"], cwd=RACINE,
                                capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        # Échec franc plutôt que skip : un garde-fou qu'on ne remarque pas
        # avoir cessé de tourner ne garde rien.
        raise AssertionError(
            "ce test énumère les fichiers versionnés et exige donc une copie "
            f"de travail git : {exc}"
        ) from exc
    fichiers = [f for f in sortie.split("\0") if f]
    assert len(fichiers) > 20, "git ls-files n'a rien rendu : ce test ne prouve rien"

    trouves = []
    for rel in fichiers:
        chemin = RACINE / rel
        if rel in EXEMPTES or not chemin.is_file():
            continue
        # La fixture .vdf est binaire ; ce qui s'y décode en texte est
        # précisément ce qu'il faut inspecter, le reste est ignoré.
        texte = chemin.read_bytes().decode("utf-8", errors="ignore").lower()
        trouves += [f"{rel} : {mot}" for mot in INTERDITS if mot in texte]
    assert trouves == [], f"références interdites : {trouves}"


def test_le_manifeste_noyau_ne_declare_aucune_source_de_bios():
    """Le dépôt est public, et pointer un dépôt de BIOS depuis un dépôt public
    est un acte de DISTRIBUTION — exactement le raisonnement qui tient les
    émulateurs au statut contesté hors d'ici, et la promesse que le README
    fait en toutes lettres : « Ça ne distribue aucune ROM, aucun BIOS, aucun
    émulateur ».

    Le mécanisme, lui, est bien dans le paquet : c'est l'ADRESSE qui doit
    rester chez le propriétaire. Ce test est ce qui applique la distinction,
    plutôt que la vigilance d'un relecteur — une seule ligne ajoutée au
    manifeste livré suffirait sinon à la renverser sans que rien ne le dise.
    """
    from retro import manifest as manifest_mod

    assert manifest_mod.load_bios_source(CORE) is None, (
        f"{CORE} déclare une source de BIOS. Elle vit dans le manifeste du "
        "PROPRIÉTAIRE, hors du dépôt : voir README, « Les BIOS »."
    )


def test_les_identifiants_de_systeme_sont_uniques_entre_profils():
    """Deux profils qui revendiquent le même système rendraient le scan
    dépendant de l'ordre de chargement."""
    vus = {}
    for pid, p in profiles.load_profiles(PROFILS).items():
        for s in p.systems:
            assert s.id not in vus, f"{s.id} revendiqué par {vus.get(s.id)} et {pid}"
            vus[s.id] = pid


# --- Le dépôt est public : une promesse fausse est un échec déguisé --------

README = RACINE / "README.md"
NOMBRES = {1: "une", 2: "deux", 3: "trois", 4: "quatre", 5: "cinq",
           6: "six", 7: "sept", 8: "huit", 9: "neuf"}


def _commandes() -> set[str]:
    """Les sous-commandes réellement offertes, lues de l'analyseur lui-même."""
    import argparse
    sous = next(a for a in cli._build_parser()._actions
                if isinstance(a, argparse._SubParsersAction))
    return set(sous.choices)


def test_le_readme_annonce_toutes_les_commandes():
    """`retro status` était absente du README, et c'est la seule commande
    faite pour un humain. Une commande que rien n'annonce n'existe pour
    personne."""
    texte = README.read_text(encoding="utf-8")
    commandes = _commandes()
    oubliees = sorted(c for c in commandes if f"`retro {c}`" not in texte)
    assert oubliees == [], f"commandes absentes du README : {oubliees}"


def test_le_readme_compte_juste_ses_commandes():
    """« Trois commandes » alors qu'il y en a quatre : le compte lui-même
    doit suivre l'analyseur."""
    texte = README.read_text(encoding="utf-8").lower()
    n = len(_commandes())
    assert f"{NOMBRES[n]} commandes" in texte, (
        f"le README doit annoncer « {NOMBRES[n]} commandes »"
    )
    faux = [m for k, m in NOMBRES.items() if k != n and f"{m} commandes" in texte]
    assert faux == [], f"compte faux dans le README : {faux}"


def test_le_readme_dit_a_quoi_sert_la_verification_des_bios():
    """Le cœur de ce sous-projet n'était mentionné nulle part."""
    texte = README.read_text(encoding="utf-8").lower()
    assert "bios" in texte.split("## ce que ça fait")[1].split("##")[0], (
        "la vérification des BIOS n'est pas décrite avec les commandes"
    )


def test_le_readme_ne_promet_pas_un_classement_que_rien_ne_produit():
    """`retro/metadata.py` n'est importé par aucun module de production, et
    `scan` écrit `extra_tags=()` en dur : les seuls tags écrits sont « Rétro »
    et le système. Le README promettait pourtant un classement « par décennie
    et par genre ». Sur un dépôt public, la promesse elle-même est un échec
    déguisé en réussite.

    Ce test se désarme tout seul le jour où le module est câblé.
    """
    production = [f for f in sorted((RACINE / "retro").rglob("*.py"))
                  if f.name != "metadata.py"]
    cable = any("metadata" in f.read_text(encoding="utf-8") for f in production)
    if cable:
        return
    lignes = README.read_text(encoding="utf-8").splitlines()
    for i, ligne in enumerate(lignes):
        if "décennie" not in ligne.lower() and "genre" not in ligne.lower():
            continue
        contexte = " ".join(lignes[max(0, i - 3):i + 4]).lower()
        assert "pas encore actif" in contexte or "n'est pas actif" in contexte, (
            f"README ligne {i + 1} : promesse de classement sans mention que "
            f"ce n'est pas encore actif — « {ligne.strip()} »"
        )


LICENCE_FILE = "LICENSE.md"
LICENCE_ID = "PolyForm-Noncommercial-1.0.0"


def test_le_depot_porte_le_texte_de_sa_licence():
    """The declared licence, the licence text shipped with the tree and the
    README must name the same licence. PolyForm requires its terms (or their
    URL) and the `Required Notice:` lines to travel with every copy."""
    licence = RACINE / LICENCE_FILE
    assert licence.is_file(), f"no {LICENCE_FILE} at the repository root"
    texte = licence.read_text(encoding="utf-8")
    for attendu in ("# PolyForm Noncommercial License 1.0.0",
                    "https://polyformproject.org/licenses/noncommercial/1.0.0",
                    "Required Notice:", "## Noncommercial Purposes"):
        assert attendu in texte, f"{LICENCE_FILE}: '{attendu}' missing"
    conf = tomllib.loads((RACINE / "pyproject.toml").read_text(encoding="utf-8"))
    assert conf["project"]["license"]["text"] == LICENCE_ID
    section = README.read_text(encoding="utf-8").split("## Licence", 1)[1]
    assert "PolyForm Noncommercial 1.0.0" in section
    assert f"({LICENCE_FILE})" in section
    assert "MIT" not in section


def test_la_licence_est_versionnee():
    """An untracked licence file only covers the working copy."""
    sortie = subprocess.run(["git", "ls-files", "-z", LICENCE_FILE], cwd=RACINE,
                            capture_output=True, text=True, check=True).stdout
    assert [f for f in sortie.split("\0") if f] == [LICENCE_FILE]


def test_les_bios_playstation_sont_interchangeables():
    """Un des trois suffit, celui de la région des jeux — c'est ce que dit le
    commentaire du profil depuis toujours. Déclarés `required = true` un par
    un, le rapport disait « MANQUANT : scph5500.bin » et « MANQUANT :
    scph5502.bin » à quelqu'un qui venait de déposer scph5501.bin, le bon.

    Le système « psx » a quitté RetroArch pour DuckStation ; le groupe l'a
    suivi. Ce test est écrit pour SUIVRE le système, pas le profil : c'est le
    besoin PlayStation qui doit rester groupé, quel que soit l'émulateur qui
    le sert un jour.
    """
    psx = next(s for p in profiles.load_profiles(PROFILS).values()
               for s in p.systems if s.id == "psx")
    groupes = {b.get("group") for b in psx.bios}
    assert groupes == {"psx-region"}, (
        f"les trois BIOS PlayStation ne forment pas un groupe : {groupes}"
    )
    assert all(b.get("region") for b in psx.bios), (
        "sans region, le rapport ne peut pas dire lequel des trois déposer"
    )


def test_toute_region_declaree_appartient_a_un_groupe():
    """`region` n'a de sens que pour départager les membres d'un groupe :
    ailleurs, c'est une clé que personne ne lit."""
    orphelines = [
        f"{pid}/{s.id}/{b['file']}"
        for pid, p in profiles.load_profiles(PROFILS).items()
        for s in p.systems for b in s.bios
        if b.get("region") and not b.get("group")
    ]
    assert orphelines == [], f"region sans group : {orphelines}"


def test_les_profils_livres_resolvent_en_chemin_local():
    """Le pont qui manquait entre les données livrées et le code qui les lit.

    Rien ne reliait `exe` — tel qu'il est écrit dans les profils du dépôt — à
    la fonction qui le traduit en chemin local. La correspondance tenait par
    convention, et c'est exactement ce qui a laissé passer le défaut : les
    fixtures portaient « retroarch.exe », les profils livrés
    « RetroArch-Win64\\retroarch.exe », et sous Linux le second ne se résout
    pas comme le premier. Aucun test n'aurait vu la différence.
    """
    charges = profiles.load_profiles(PROFILS)
    assert charges, "aucun profil livré : ce test ne prouve rien"
    composes = 0
    for pid, profil in charges.items():
        chemin = install.emulator_exe(pathlib.Path("/Emulation"), "Dir", profil.exe)
        assert "\\" not in str(chemin), \
            f"{pid} : séparateur Windows non traduit dans {chemin}"
        assert chemin.name.lower().endswith(".exe"), f"{pid} : {chemin}"
        composes += len(pathlib.PurePosixPath(str(chemin)).parts) > 4
    # Les archives officielles ont un dossier racine : au moins un profil livré
    # porte donc un exe en PLUSIEURS composants. Si ce compte tombe à zéro, les
    # fixtures plates redeviennent représentatives — et le trou se rouvre.
    assert composes, "aucun profil livré n'exerce la traduction des séparateurs"


def test_chaque_gabarit_livre_guillemete_la_rom():
    """Un chemin de ROM porte des espaces : « Halo 2 (USA).iso ».

    Non guillemeté dans le gabarit, il arrive à l'émulateur découpé en
    plusieurs arguments — l'émulateur ne trouve pas le fichier, ou pire,
    s'ouvre sur son propre menu et la console a l'air de fonctionner. Rien
    d'autre ici ne le verrait : `load_profile` n'exige que la PRÉSENCE de
    {rom}, pas ses guillemets, et les fixtures des autres tests n'ont pas
    d'espace dans leurs noms.
    """
    nus = [
        f"{pid}/{s.id}"
        for pid, p in profiles.load_profiles(PROFILS).items()
        for s in p.systems
        # {rom_id} porte lui aussi des espaces — « Uncharted Golden Abyss »
        # est un nom de dossier possible — et il se guillemette pour la même
        # raison. Un gabarit peut porter l'un ou l'autre, jamais aucun des
        # deux : `load_profile` le refuse.
        if '"{rom}"' not in s.launch and '"{rom_id}"' not in s.launch
    ]
    assert nus == [], (
        f"gabarits dont {{rom}} ou {{rom_id}} n'est pas guillemeté : {nus}")


def test_chaque_profil_livre_lance_en_plein_ecran():
    """Un émulateur qui s'ouvre en fenêtre sur un écran de télévision est une
    panne silencieuse : le jeu tourne, personne ne le voit en entier, et rien
    ne dit qu'une option manque.

    Le vocabulaire diffère d'un émulateur à l'autre — -fullscreen, -f,
    -full-screen, --fullscreen, ou une valeur de configuration transitoire
    chez Flycast — donc la garde est délibérément large : elle exige que le
    mot apparaisse, pas qu'il prenne une forme précise. Elle attrape le seul
    défaut qui compte, l'oubli pur et simple.
    """
    sans = [
        f"{pid}/{s.id}"
        for pid, p in profiles.load_profiles(PROFILS).items()
        for s in p.systems
        if "fullscreen" not in s.launch.replace("-", "").lower()
        and " -f " not in f" {s.launch} "
    ]
    assert sans == [], f"gabarits sans plein écran : {sans}"


def test_le_dossier_racine_de_cemu_suit_la_version_du_manifeste():
    """Cemu est le seul émulateur livré dont le dossier racine d'archive porte
    le numéro de version : `Cemu_2.6\\`.

    Faire monter le manifeste à la version suivante sans toucher au profil
    ferait pointer Steam sur `Cemu_2.6\\Cemu.exe`, qui n'existerait plus — et
    le seul symptôme serait un raccourci qui ne démarre pas. Retirer le
    préfixe entier aurait le même effet.

    Rien d'autre ne le verrait : `test_les_profils_livres_resolvent_en_chemin_
    local` se contente qu'UN profil livré ait un exe en plusieurs composants,
    et RetroArch et Dolphin le lui donnent déjà — un Cemu redevenu plat y
    passerait inaperçu. Mesuré : la mutation `exe = 'Cemu.exe'` laissait tout
    le fichier vert.
    """
    version = manifest.load_manifest(CORE)["cemu"].version
    exe = profiles.load_profiles(PROFILS)["cemu"].exe
    racine = pathlib.PureWindowsPath(exe).parts[0]
    assert racine == f"Cemu_{version}", (
        f"le profil Cemu part de « {racine} » alors que le manifeste déclare "
        f"la version {version} : l'archive dépose ses fichiers dans "
        f"« Cemu_{version}\\ ». Corriger exe = « {exe} »."
    )


# --- le script de compilation du lanceur --------------------------------

def test_le_script_de_compilation_n_est_pas_en_utf8():
    r"""cmd.exe coupe une ligne sur un caractère UTF-8, y compris en commentaire.

    Mesuré sur la VM le 2026-08-27 : le script a compilé le lanceur
    CORRECTEMENT tout en crachant huit « 'ucun' is not recognized as an
    internal or external command » venus de ses propres `rem`. Une réussite qui
    a l'air d'un échec est aussi mauvaise que l'inverse — et personne n'aurait
    lu la seule ligne qui comptait au milieu des huit autres.

    En page de code 8 bits, chaque caractère tient sur un octet : le parsing
    est sûr. Le test porte sur l'ENCODAGE et non sur l'absence d'accents, pour
    que le script reste écrit en français correct.
    """
    from retro import launcher
    octets = (launcher.SOURCES / "compiler.cmd").read_bytes()
    # Décodable en cp850 : c'est la condition qui rend le parsing sûr.
    texte = octets.decode("cp850")
    assert "csc.exe" in texte
    # Et surtout PAS de séquence multi-octets UTF-8, qui serait le défaut
    # mesuré : un « é » y vaut deux octets, dont cmd coupe la ligne.
    accentues = [o for o in octets if o > 127]
    assert b"\xc3" not in octets and b"\xe2" not in octets, (
        "le script semble encodé en UTF-8 : cmd.exe couperait ses lignes")
    assert accentues, ("le script a perdu ses accents — l'encodage cp850 les "
                       "porte, il n'y a pas à les remplacer")


def test_la_source_du_lanceur_est_en_utf8_avec_bom():
    """csc.exe lit un .cs dans la page de code locale SANS BOM : les messages
    d'erreur que le lanceur affiche au propriétaire y perdraient leurs accents,
    sur sa télévision et dans son journal."""
    from retro import launcher
    octets = (launcher.SOURCES / launcher.SOURCE).read_bytes()
    assert octets.startswith(b"\xef\xbb\xbf"), "BOM UTF-8 absent"
    octets.decode("utf-8-sig")


def test_le_lanceur_n_envoie_jamais_vers_retro_sync():
    """C'est `retro scan` qui écrit les plans de lancement — `cli._cmd_scan`
    est le seul appelant de `launcher.ecrire_plan`. Trois diagnostics du
    lanceur disaient pourtant « relancer retro sync », dont celui qu'un
    lanceur neuf produit sur un plan écrit par une version antérieure : le
    propriétaire lançait `retro sync`, rien ne changeait, et le message
    revenait à l'identique au lancement suivant.

    Le contrôle porte sur TOUT le fichier, commentaires compris : la
    correction ne tient que si personne ne réintroduit la formule.
    """
    from retro import launcher
    texte = (launcher.SOURCES / launcher.SOURCE).read_text(encoding="utf-8-sig")
    fautives = [f"ligne {n + 1} : {l.strip()}"
                for n, l in enumerate(texte.splitlines()) if "retro sync" in l]
    assert fautives == [], (
        "retro-launch.cs envoie vers « retro sync » alors que c'est "
        "« retro scan » qui écrit les plans : " + " | ".join(fautives)
    )


def test_chaque_profil_livre_dit_ou_en_est_son_amorcage():
    """« Un bloc absent sans explication ne se distingue pas d'un bloc
    oublié » (la conception de l'amorçage), et `retro status` renvoie
    justement au profil : « aucune configuration à poser (voir son profil) ».
    Un profil muet envoie donc le propriétaire lire une page qui ne dit rien —
    neuf fois de suite, ce qui était l'état livré.

    Le test se désarme profil par profil : celui qui PORTE un bloc n'a plus
    rien à expliquer.
    """
    for f in sorted(PROFILS.glob("*.toml")):
        if profiles.load_profile(f).bootstraps:
            continue
        commentaires = "\n".join(l for l in f.read_text(encoding="utf-8").splitlines()
                                 if l.lstrip().startswith("#"))
        assert "[bootstrap]" in commentaires, (
            f"{f.name} : aucun commentaire ne dit pourquoi ce profil n'a pas "
            "de bloc [[bootstrap]]"
        )
        assert "mesur" in commentaires.lower(), (
            f"{f.name} : le commentaire ne dit pas que l'amorçage reste à "
            "mesurer sur la machine — sans quoi rien ne distingue « pas "
            "encore regardé » de « cet émulateur se débrouille »"
        )


# Les valeurs de ratio qui ÉTIRENT l'image, lues dans les révisions épinglées
# au manifeste. Ce sont les seules déformations que ces deux émulateurs
# savent produire, et aucune n'est sur l'axe du remplissage : les nommer ici
# ferme la porte à celui qui, cherchant à « remplir davantage », les prendrait
# pour la solution.
#   - RetroArch 1.22.2 : ASPECT_RATIO_FULL, dernière valeur de l'enum
#     aspect_ratio de gfx/video_defines.h, soit l'indice 24 ;
#   - Dolphin 2606a : AspectMode::Stretch = 3 et AspectMode::CustomStretch = 5
#     dans Source/Core/VideoCommon/VideoConfig.h.
ETIREMENTS = (
    'aspect_ratio_index = "24"',
    "AspectRatio=3",
    "AspectRatio=5",
)


def _modes_livres():
    """Chaque mode de rendu déclaré par un profil livré, nommé."""
    for pid, p in sorted(profiles.load_profiles(PROFILS).items()):
        for s in p.systems:
            if s.render is None:
                continue
            yield f"{pid}/{s.id}/native", s.render.native
            yield f"{pid}/{s.id}/full", s.render.full


def test_aucun_reglage_livre_n_etire_l_image():
    """L'objectif de la console est « le plus possible de l'écran SANS étirer
    l'image ». Les deux émulateurs qui pilotent leur rendu savent étirer ;
    aucun réglage livré ne doit le demander, et un jour où quelqu'un
    confondrait « remplir » et « étirer », c'est ici que ça se verrait — pas
    sur la télévision."""
    fautifs = [
        f"{nom} : {mauvais}"
        for nom, mode in _modes_livres()
        for mauvais in ETIREMENTS
        if mauvais in mode.args + mode.crt + mode.config
    ]
    assert fautifs == [], f"réglages qui déforment l'image : {fautifs}"


def test_chaque_mode_livre_tranche_sur_le_remplissage():
    """Le troisième axe de la dette D2. Un mode qui ne le tranche pas laisse
    l'émulateur décider seul du cadrage : sur neuf émulateurs configurés par
    neuf équipes, ce n'est pas une console, c'est neuf comportements.

    Le test se désarme mode par mode, comme celui de l'amorçage : un mode
    déclaré VIDE ne passe rien à l'émulateur — il n'a pas de remplissage à
    régler, et sa 'note' dit déjà pourquoi.
    """
    from retro import render

    muets = [nom for nom, mode in _modes_livres()
             if render.resoudre_remplissage(nom.rsplit("/", 1)[1],
                                            mode).remplissage
             == render.NON_MESURE]
    assert muets == [], (
        "modes de rendu livrés qui ne disent rien du remplissage : "
        f"{muets}. Déclarer 'fill' — les arguments qui le règlent existent — "
        "ou 'fill_absent', qui dit que cet émulateur n'en expose aucun."
    )


# Ce que la console IMPOSE dans le settings.ini de DuckStation, arbitré par le
# propriétaire le 2026-08-29 : ces clés, et pas une de plus. Sans elles, un jeu
# ne démarre pas sans clavier — l'assistant de première configuration ou la
# fenêtre de mise à jour s'ouvrent par-dessus, et le plein écran manque — ou il
# démarre sans qu'aucun bouton ne réponde. Tout le reste du bloc est une
# PRÉFÉRENCE, posée une fois puis laissée au propriétaire : la liste est ici
# pour qu'un ajout se voie en revue.
# L'ordre est celui du FICHIER, pas celui dans lequel ils ont été énoncés :
# regrouper les deux clés de [Main] évite de déclarer la section deux fois.
#
# [Pad1] A REJOINT L'ENSEMBLE IMPOSÉ le 2026-08-29, et cet élargissement a été
# décidé, pas subi. Deux raisons, et elles sont mesurées :
#
#   1. Sous « -batch -nogui » — le seul mode que la console emploie —
#      DuckStation ne rouvre jamais son settings.ini. Un régime « si-absent »
#      ne poserait donc ces liaisons sur AUCUNE console déjà jouée, où le
#      fichier existe déjà. Ce que la console doit garantir, c'est qu'un jeu
#      répond à la manette ; « si-absent » ne le garantit pas.
#   2. Ce n'est PAS une préférence reprise au propriétaire par mégarde : sans
#      ces vingt-sept lignes, la manette est muette — c'est la dette D3,
#      constatée le 2026-08-28 sur Crash Team Racing. Le prix, lui, est réel
#      et il est écrit dans le profil : le propriétaire ne peut plus remapper
#      sa manette depuis l'interface de DuckStation, puisque le lancement
#      suivant repose ces liaisons.
#
# Les vingt-sept LIAISONS sont celles que l'assistant de DuckStation a ÉCRITES
# lui-même le 2026-08-29 — ni plus, ni moins. Aucune clé « Type » : DuckStation
# n'en écrit pas, et la liste ne prétend pas mieux savoir.
#
# DEUX CLÉS ONT REJOINT L'ENSEMBLE IMPOSÉ le 2026-08-29 au soir, et cette garde
# a échoué avant d'être mise à jour — c'est son rôle. Ni l'une ni l'autre n'est
# une liaison, et ni l'une ni l'autre n'est une préférence :
#
#   · [Display] CropMode = Borders — sans elle, l'image porte des bandes que
#     personne ne peut retirer du canapé. Confirmé par le propriétaire.
#   · [Pad1] ForceAnalogOnReset = false — sans elle, Crash Team Racing ne
#     répond à AUCUN bouton, les vingt-sept liaisons fussent-elles justes.
#     Confirmé par le propriétaire : la manette répond dès le lancement.
#
# Le prix de la seconde est écrit dans le profil et il est réel : le réglage
# est GLOBAL, donc les jeux qui veulent l'analogique (Gran Turismo, Ape Escape,
# Metal Gear Solid) démarreront en mode numérique. La bascule reste mappée sur
# `Analog = SDL-0/Guide`.
_PAD1_CLES = (
    ("Pad1", "Analog"),
    ("Pad1", "Circle"),
    ("Pad1", "Cross"),
    ("Pad1", "Down"),
    ("Pad1", "ForceAnalogOnReset"),
    ("Pad1", "L1"),
    ("Pad1", "L2"),
    ("Pad1", "L3"),
    ("Pad1", "LDown"),
    ("Pad1", "LLeft"),
    ("Pad1", "LRight"),
    ("Pad1", "LUp"),
    ("Pad1", "LargeMotor"),
    ("Pad1", "Left"),
    ("Pad1", "R1"),
    ("Pad1", "R2"),
    ("Pad1", "R3"),
    ("Pad1", "RDown"),
    ("Pad1", "RLeft"),
    ("Pad1", "RRight"),
    ("Pad1", "RUp"),
    ("Pad1", "Right"),
    ("Pad1", "Select"),
    ("Pad1", "SmallMotor"),
    ("Pad1", "Square"),
    ("Pad1", "Start"),
    ("Pad1", "Triangle"),
    ("Pad1", "Up"),
)

DUCKSTATION_IMPOSE = (
    ("Main", "SetupWizardIncomplete"),
    ("Main", "StartFullscreen"),
    ("AutoUpdater", "CheckAtStartup"),
    # Ajoutée le 2026-08-29, dette D2 : le cadrage. `Borders` vient de la
    # SOURCE de DuckStation (src/core/settings.cpp, s_display_crop_mode_names)
    # et non des chaînes du binaire, qui ne donnent que les libellés de
    # l'interface — deux tentatives ont échoué là-dessus avant celle-ci.
    ("Display", "CropMode"),
    ("Pad1", "Analog"),
    ("Pad1", "Circle"),
    ("Pad1", "Cross"),
    ("Pad1", "Down"),
    # Ajoutée le 2026-08-29, dette D3, et ce n'est PAS une liaison : booléen,
    # défaut `true` dans src/core/analog_controller.cpp. Crash Team Racing est
    # un jeu d'avant l'analogique ; forcé en analogique il ne répond pas, les
    # vingt-sept liaisons ci-dessous fussent-elles justes.
    ("Pad1", "ForceAnalogOnReset"),
    ("Pad1", "L1"),
    ("Pad1", "L2"),
    ("Pad1", "L3"),
    ("Pad1", "LDown"),
    ("Pad1", "LLeft"),
    ("Pad1", "LRight"),
    ("Pad1", "LUp"),
    ("Pad1", "LargeMotor"),
    ("Pad1", "Left"),
    ("Pad1", "R1"),
    ("Pad1", "R2"),
    ("Pad1", "R3"),
    ("Pad1", "RDown"),
    ("Pad1", "RLeft"),
    ("Pad1", "RRight"),
    ("Pad1", "RUp"),
    ("Pad1", "Right"),
    ("Pad1", "Select"),
    ("Pad1", "SmallMotor"),
    ("Pad1", "Square"),
    ("Pad1", "Start"),
    ("Pad1", "Triangle"),
    ("Pad1", "Up"),
    # Port 2, 2026-09-26: `Type` first, because DuckStation defaults the
    # second port to None (settings.h, DEFAULT_CONTROLLER_2_TYPE); then the
    # same keys as [Pad1], ForceAnalogOnReset included.
    ("Pad2", "Type"),
    *(("Pad2", c) for s, c in _PAD1_CLES),
)


def _cles_ini(texte: str) -> list[tuple[str, str]]:
    """Les couples (section, clé) d'un fragment INI, dans l'ordre."""
    section, cles = "", []
    for ligne in texte.splitlines():
        nu = ligne.strip()
        if not nu or nu[0] in ";#":
            continue
        if nu.startswith("[") and nu.endswith("]"):
            section = nu[1:-1].strip()
        elif "=" in nu:
            cles.append((section, nu.split("=", 1)[0].strip()))
    return cles


def _lignes_actives(fragment: str) -> list[str]:
    """Les lignes d'un fragment qui RÈGLENT quelque chose, commentaires exclus.

    Les deux syntaxes livrées sont écartées ensemble — « ; » de l'INI de
    QSettings et « # » du YAML. Un fragment d'amorçage n'est pas toujours de
    l'INI, et un garde qui ne saurait lire qu'un format se tairait sur l'autre
    par accident de forme, ce qui se lit comme une absence de faute.
    """
    return [l.strip() for l in fragment.splitlines()
            if l.strip() and not l.lstrip().startswith((";", "#"))]


def test_duckstation_n_impose_que_ce_que_le_proprietaire_a_approuve():
    """Élargir ce que la console impose, c'est reprendre au propriétaire un
    réglage qu'il croyait sien — et il ne s'en apercevrait qu'en le voyant
    revenir après l'avoir changé. L'ajout doit se voir en revue."""
    b, = profiles.load_profiles(PROFILS)["duckstation"].bootstraps
    assert tuple(_cles_ini(b.enforced)) == DUCKSTATION_IMPOSE


def test_aucune_preference_livree_n_est_reposee_a_chaque_lancement():
    """La règle générale dont la liste ci-dessus est le cas particulier :
    aucune clé ne doit être à la fois posée une fois et imposée."""
    fautifs = []
    for pid, p in sorted(profiles.load_profiles(PROFILS).items()):
        for b in p.bootstraps:
            if not b.enforced:
                continue
            deux = set(_cles_ini(b.content)) & set(_cles_ini(b.enforced))
            if deux:
                fautifs.append((pid, b.target, sorted(deux)))
    assert fautifs == [], f"clés dans les deux régimes : {fautifs}"


# --- Manettes livrées : ce qu'aucun profil n'a le droit d'inventer --------

def test_chaque_profil_livre_dit_ce_qu_il_sait_de_sa_manette():
    """Le défaut du code — « inconnu » — est le bon état d'un profil du
    propriétaire qui se tait. Il n'est PAS acceptable d'un profil livré : le
    lecteur de `retroarch.toml` doit pouvoir y lire si sa manette a été
    mesurée, sans aller déduire un silence d'une valeur par défaut écrite
    ailleurs. C'est la même exigence que le bloc [bootstrap] absent, qui doit
    dire pourquoi il est absent.
    """
    for f in sorted(PROFILS.glob("*.toml")):
        with f.open("rb") as fh:
            brut = tomllib.load(fh)
        assert "mapping" in brut.get("input", {}), (
            f"{f.name} : [input] ne déclare pas 'mapping'. Rien n'y distingue "
            "« cet émulateur trouve sa manette seul » de « personne n'a "
            "jamais regardé » — et c'est cette confusion qui a laissé "
            "DuckStation muet sur Crash Team Racing."
        )


def test_duckstation_declare_son_releve_clos_sans_pretendre_a_l_automatique():
    """Dette D3, close le 2026-08-29 — et le champ doit dire COMMENT.

    L'histoire tient en trois dates. Le 2026-08-28 : le jeu démarre, la manette
    ne répond pas, alors que le plan des manettes rangeait DuckStation parmi
    les émulateurs qui « détectent bien tout seuls ». Le 2026-08-29 au matin :
    les vingt-sept liaisons sont relevées, écrites par l'assistant de
    DuckStation lui-même, mais personne n'a encore vu un bouton agir. Le
    2026-08-29 : le propriétaire confirme que Crash Team Racing répond à la
    manette. Les trois conditions de la procédure sont remplies.

    LE CHAMP NE PEUT PAS VALOIR « auto », ET C'EST LE CŒUR DE CE TEST.
    « auto » veut dire « cet émulateur trouve sa manette seul » — c'est très
    exactement ce que D3 a réfuté. DuckStation ne la trouve que parce que la
    console lui impose vingt-huit clés de [Pad1]. Le jour où quelqu'un
    « simplifierait » ce champ en `auto`, plus rien dans le dépôt ne dirait
    que retirer `enforced` rend la console muette.

    Il ne peut pas valoir « a-relever » non plus : `retro status` annoncerait
    une manette muette sur le seul émulateur dont un bouton ait été VU agir.
    Ni « inconnu », qui effacerait la mesure. D'où le quatrième état.
    """
    profil = profiles.load_profile(PROFILS / "duckstation.toml")
    assert profil.input_mapping == profiles.MAPPING_RELEVE
    assert profil.input_mapping != profiles.MAPPING_AUTO
    assert "Pad1" in profil.input_mapping_where


def test_aucun_profil_livre_ne_pose_de_liaison_de_manette():
    """La garde de D3, et la seule mécanisable.

    Un relevé n'est valide que fait par l'émulateur lui-même, dans sa propre
    configuration, une fois le pad choisi dans son interface (plan des
    manettes, tâche 1 — quatre identifiants relevés pour une seule manette
    physique, un seul bon). Une liaison écrite d'après une recette est donc
    fausse, et son échec est INDISCERNABLE de l'absence de liaison :
    l'émulateur l'ignore sans un mot. Huit des neuf profils livrés n'ont
    toujours aucun relevé.

    DuckStation fait exception depuis le 2026-08-29, et l'exception est
    NOMMÉE : ses vingt-sept liaisons ont été écrites par son propre assistant,
    et elles vivent dans `enforced` — pas ici. `content` reste, pour les neuf
    profils, un endroit où aucune liaison de manette n'a le droit d'être : ce
    qu'on y poserait ne serait posé que sur une console qui n'a jamais joué.
    """
    for f in sorted(PROFILS.glob("*.toml")):
        profil = profiles.load_profile(f)
        if profil.input_mapping == profiles.MAPPING_AUTO:
            continue
        for b in profil.bootstraps:
            actives = _lignes_actives(b.content)
            if b.target.lower().endswith(".yml"):
                # « bindings/… » est une forme d'INI : ce garde ne dirait RIEN
                # d'un YAML, et se taire sur un format qu'on ne sait pas lire
                # se lit comme une absence de faute. Les cibles YAML livrées
                # sont donc NOMMÉES une à une, chacune avec sa propre règle ;
                # une troisième devra l'être aussi, sinon le garde ne garde
                # plus rien.
                assert f.stem in ("rpcs3", "vita3k"), (
                    f"{f.name} : une cible YAML dont ce garde ne sait rien "
                    "dire. Les exceptions de RPCS3 et de Vita3K sont nommées ; "
                    "une troisième doit l'être aussi, ou le garde ne garde "
                    "plus rien.")
                if f.stem == "rpcs3" and b.target.endswith("config.yml"):
                    # The system-language target (2026-09-26) poses a header
                    # only; its one key comes from the language table.
                    assert actives == [], (
                        f"{f.name} : {b.target} pose des lignes actives "
                        f"une fois pour toutes — {actives}")
                elif f.stem == "rpcs3":
                    # Son contenu est gelé ligne à ligne : toute liaison qu'on
                    # y glisserait se verrait ici.
                    assert tuple(actives) == RPCS3_MANETTE, (
                        f"{f.name} : le contenu de {b.target} n'est plus celui "
                        f"qui est gelé — reçu {actives}. Handler et Device ne "
                        "sont pas des liaisons, ils CHOISISSENT le "
                        "gestionnaire ; tout le reste en serait une, et serait "
                        "faux.")
                else:
                    # Vita3K ne pose RIEN en `content` : son unique réglage
                    # YAML est imposé (`warn-missing-firmware`), donc reposé à
                    # chaque lancement, et il vit dans `enforced`. Exiger le
                    # vide est plus fort que d'y chercher des liaisons : la
                    # règle ne dépend pas de savoir à quoi une liaison Vita
                    # ressemblerait, ce que personne n'a relevé.
                    assert actives == [], (
                        f"{f.name} : le bloc visant {b.target} pose désormais "
                        f"quelque chose en `content` — reçu {actives}. Ce "
                        "profil n'a aucun relevé de manette : ce qu'on y "
                        "poserait serait écrit d'après une recette, donc faux, "
                        "et son échec serait indiscernable de l'absence.")
                continue
            fautives = [l for l in actives if l.lower().startswith("bindings/")]
            assert fautives == [], (
                f"{f.name} : le bloc [[bootstrap]] visant {b.target} pose des "
                "liaisons de manette alors que son [input] mapping vaut "
                f"« {profil.input_mapping} » : " + " | ".join(fautives)
            )


def test_les_liaisons_de_duckstation_sont_imposees_et_non_posees_une_fois():
    """Le régime de [Pad1], et il n'est pas interchangeable.

    Le squelette entièrement commenté que ce test gardait jusqu'au 2026-08-29
    n'a plus lieu d'être : les liaisons ont été relevées, elles sont réelles,
    et elles vivent désormais dans `enforced`.

    `content` ne les poserait JAMAIS sur une console déjà jouée : le fichier y
    existe, et le régime « si-absent » passe son chemin. Or DuckStation ne
    rouvre jamais ce fichier sous « -batch -nogui » (mesuré le 2026-08-29 :
    cinq heures et demie de jeu sans une écriture), donc rien ne viendrait
    jamais réparer la manette. Les deux moitiés de ce test disent la même
    chose : [Pad1] est dans `enforced`, et NULLE PART dans `content`.
    """
    b, = profiles.load_profile(PROFILS / "duckstation.toml").bootstraps
    pad_impose = [c for s, c in _cles_ini(b.enforced) if s == "Pad1"]
    liaisons = [c for c in pad_impose if c != "ForceAnalogOnReset"]
    assert len(liaisons) == 27, (
        "duckstation.toml : `enforced` ne porte plus les vingt-sept liaisons "
        f"relevées le 2026-08-29, mais {len(liaisons)}. Elles ont été "
        "écrites par DuckStation lui-même ; en retirer une, c'est rendre un "
        "bouton muet sans qu'aucun message ne le dise."
    )
    # La vingt-huitième clé de [Pad1] n'est PAS une liaison, et elle est
    # exigée à part : sans elle, les vingt-sept ci-dessus sont justes et Crash
    # Team Racing ne répond à rien. Deux causes, un seul symptôme.
    assert "ForceAnalogOnReset" in pad_impose, (
        "duckstation.toml : [Pad1] n'impose plus ForceAnalogOnReset. Son "
        "défaut est `true` (src/core/analog_controller.cpp) et un jeu d'avant "
        "l'analogique ne répond alors à aucun bouton — la manette est muette "
        "exactement comme si les liaisons manquaient."
    )
    pad_pose = [c for s, c in _cles_ini(b.content) if s == "Pad1"]
    assert pad_pose == [], (
        "duckstation.toml : des liaisons de manette sont passées dans "
        "`content`, qui n'est posé que si le fichier est ABSENT. Sur une "
        f"console déjà jouée elles ne seraient jamais écrites : {pad_pose}"
    )


def test_la_procedure_de_releve_existe_et_est_atteignable():
    """`retro status` renvoie le propriétaire vers cette page : un renvoi qui
    ne mène nulle part est pire que pas de renvoi — il se lit comme une
    procédure existante que le lecteur n'arriverait pas à trouver."""
    from retro import status
    procedure = RACINE / "docs" / "releve-manettes.md"
    assert procedure.is_file(), f"{procedure} n'existe pas"
    assert status.PROCEDURE_RELEVE.endswith("releve-manettes.md")
    assert (RACINE / status.PROCEDURE_RELEVE).is_file()


def _valeurs_de_section(texte: str, section: str, cles: set) -> list[str]:
    """The values of `cles` inside one INI section of a fragment."""
    courante, sortie = "", []
    for ligne in texte.splitlines():
        nu = ligne.strip()
        if nu.startswith("[") and nu.endswith("]"):
            courante = nu[1:-1]
        elif "=" in nu and courante == section:
            cle, valeur = nu.split("=", 1)
            if cle.strip() in cles:
                sortie.append(valeur.strip())
    return sortie


def test_les_liaisons_de_duckstation_portent_la_forme_qu_il_a_ecrite():
    """La forme de `[Pad1]` n'est pas supposée : elle est RELEVÉE.

    Le 2026-08-29, sur l'invité NIVUUS-WIN (`provision_version` B1,
    DuckStation v0.1-11609), l'assistant de DuckStation a écrit lui-même ces
    lignes après un appariement automatique, pad virtuel d'Apollo branché. Ce
    test garde ce que ce relevé a TRANCHÉ, et refuse chacune des formes qui
    avaient été envisagées puis mesurées fausses ou non retenues :

      - des clés `Bindings/…` — c'est la forme de PCSX2, absente du binaire de
        DuckStation, et `docs/dettes.md` la supposait à tort ;
      - `XInput-0/…` — les deux gabarits existent dans le binaire, mais
        DuckStation a écrit `SDL-0`. Ne pas choisir était honnête tant que rien
        n'était relevé ; choisir AUTRE CHOSE que ce qu'il a écrit ne l'est
        plus ;
      - une clé `Type` — DuckStation n'en écrit AUCUNE. En ajouter une serait
        prétendre en savoir plus que l'émulateur sur son propre fichier, et
        c'est exactement la faute que ce dépôt refuse.

    Le silence est le danger de fond : une liaison qui ne correspond à rien est
    ignorée sans un mot, et la manette reste muette comme si la section était
    vide. Aucune de ces fautes ne se verrait autrement qu'ici.
    """
    b, = profiles.load_profile(PROFILS / "duckstation.toml").bootstraps
    pad = [(s, c) for s, c in _cles_ini(b.enforced) if s == "Pad1"]

    fautives = [c for _, c in pad if c.lower().startswith("bindings/")]
    assert fautives == [], (
        "duckstation.toml : [Pad1] porte des clés « Bindings/ », forme "
        "relevée ABSENTE de l'exécutable de DuckStation le 2026-08-29. C'est "
        "la forme de PCSX2 : " + " | ".join(fautives)
    )
    # Judged per SECTION. This used to read `"Type" not in dict(pairs)`,
    # which looked the word up among section NAMES and could never fail.
    assert "Type" not in {c for _, c in pad}, (
        "duckstation.toml : [Pad1] porte une clé « Type » que DuckStation n'a "
        "PAS écrite. Le fragment imposé est ce que l'émulateur a produit, pas "
        "ce qu'on aurait cru bon d'y ajouter."
    )
    # [Pad2] is the opposite case, and it is measured: the second port
    # defaults to None, so without `Type` it is configured and unplugged.
    port2 = _valeurs_de_section(b.enforced, "Pad2", {"Type"})
    assert port2 == ["AnalogController"], (
        "duckstation.toml: [Pad2] must declare Type = AnalogController — "
        f"got {port2}. DEFAULT_CONTROLLER_2_TYPE is None.")

    # Les valeurs, relues dans le fragment : toutes SDL-0, aucune XInput.
    #
    # ForceAnalogOnReset est exclue NOMMÉMENT, et il faut que ce soit nommé :
    # c'est la seule clé de [Pad1] qui ne soit pas une liaison — un booléen,
    # pas un périphérique. L'exclure par un test de forme (« ce qui ne
    # ressemble pas à une liaison ») rouvrirait la porte qu'on ferme ici : une
    # liaison mal écrite s'exclurait elle-même du contrôle.
    liaisons = {c for _, c in pad} - {"ForceAnalogOnReset"}
    valeurs = _valeurs_de_section(b.enforced, "Pad1", liaisons)
    hors = [v for v in valeurs if not v.startswith("SDL-0/")]
    # Port 2 targets SDL player index 1, and nothing else.
    hors2 = [v for v in _valeurs_de_section(b.enforced, "Pad2", liaisons)
             if not v.startswith("SDL-1/")]
    assert hors2 == [], (
        "duckstation.toml: [Pad2] bindings do not all target SDL-1: "
        + " | ".join(hors2))
    assert hors == [], (
        "duckstation.toml : des liaisons de [Pad1] ne portent pas "
        "l'identifiant « SDL-0 » relevé le 2026-08-29 : " + " | ".join(hors)
    )
    # Cette garde a cessé d'être isolée : depuis que le profil déclare
    # « rumble = pose », ces deux liaisons sont la PREUVE MATÉRIELLE de l'état
    # déclaré, et `profils_qui_declarent_un_rumble_sans_le_poser` s'appuie
    # dessus. Les retirer ne ferait pas que perdre un maillon de D1 : ça
    # rendrait le champ menteur.
    assert any(v.endswith(("LargeMotor", "SmallMotor")) for v in valeurs), (
        "duckstation.toml : les deux liaisons de vibration (LargeMotor, "
        "SmallMotor) ont disparu de [Pad1]. Elles font partie de ce que "
        "DuckStation a écrit, elles sont un maillon de la dette D1, et elles "
        "sont ce qui soutient « rumble = pose » dans son bloc [input]."
    )


def test_une_bibliotheque_vita_ne_porte_que_des_applications_installees():
    """L'ARBITRAGE S'EST INVERSÉ LE 2026-08-30, ET UNE DESTRUCTION L'A DÉCIDÉ.

    Ce test exigeait auparavant que le système Vita couvre DEUX formes : le
    .vpk, un fichier, et l'application installée, un dossier. La seconde
    reste ; la première est retirée, et voici la mesure.

    L'aide de Vita3K décrit son argument positionnel ainsi : « Path to the app
    with a .vpk/.zip extension or folder of content to INSTALL & run ».
    Passer le dossier d'une application déjà installée la réinstalle donc
    par-dessus elle-même — et cela l'a DÉTRUITE : ux0\\app\\PCSF00012 a perdu
    son eboot.bin et son param.sfo, son titre est retombé sur son identifiant,
    et Vita3K refusait de la démarrer (« Failed to read module file
    app0:eboot.bin »). Un lancement qui détruit ce qu'il devait lancer.

    La commande qui LANCE est « -r <identifiant de titre> », qui ne prend pas
    un chemin. Et un .vpk n'est pas un jeu : c'est un paquet d'INSTALLATION,
    dont une entrée Steam lancerait l'installateur — le raisonnement déjà
    écrit pour le .pkg de la PS4, mot pour mot.
    """
    vita = next((s for p in profiles.load_profiles(PROFILS).values()
                 for s in p.systems if s.id == "vita"), None)
    assert vita is not None, "aucun profil livré ne couvre la PS Vita"
    assert vita.app_dir_marker, (
        "le système Vita ne déclare pas à quoi se reconnaît une application "
        "installée : ses dossiers de jeux resteraient invisibles au scan"
    )
    assert vita.extensions == (), (
        f"le système Vita déclare des extensions ({vita.extensions}) : un "
        ".vpk est un paquet d'installation, et le lancer réinstalle — donc "
        "détruit — l'application déjà en place. Mesuré le 2026-08-30."
    )
    assert "{rom_id}" in vita.launch and "{rom}" not in vita.launch.replace(
        "{rom_id}", ""), (
        f"le gabarit Vita doit lancer par IDENTIFIANT et non par chemin : "
        f"{vita.launch!r}"
    )


# L'EXEMPTION EST VIDE DEPUIS LE 2026-08-29, et c'est le rappel qui a joué.
#
# duckstation.toml y figurait, ICI et nulle part ailleurs : sa manette entière
# était muette — aucun bouton ne répondait, mesuré le 2026-08-28 sur Crash Team
# Racing, dette D3 — et sur un émulateur qui ne voit pas sa manette, la
# vibration n'est pas mesurable. L'exemption disait de retirer ce nom le jour
# où D3 se clôt. D3 s'est close le 2026-08-29 (le propriétaire a vu la manette
# répondre dans CTR), le nom est retiré, et le profil doit donc dire où en est
# sa vibration comme les neuf autres.
#
# Ce qu'il en dit, et c'est tout ce qu'on en sait : LargeMotor et SmallMotor
# ont été écrits par l'assistant de DuckStation, ils ont la bonne forme, et
# PERSONNE NE LES A VUS FAIRE VIBRER quoi que ce soit. La garde n'exige pas
# une vibration qui marche — elle exige que le profil ne laisse pas croire
# qu'elle marche.
#
# ELLE RESTE VIDE, ET ELLE LE RESTERA. Depuis que l'état vit dans le champ
# `[input] rumble`, le désarmement ne passe plus par cette liste : il se fait
# profil par profil, sur le modèle exact de la garde de [[bootstrap]] — un
# profil qui déclare un état MESURÉ (`pose`, `vu`, `absent`) n'a plus d'aveu à
# écrire, son champ le dit et `retro status` le relaie. Une exemption
# nominative dispenserait un profil de l'un ET de l'autre, ce qui est
# exactement le silence que D1 reproche.
SANS_NOTE_DE_VIBRATION: frozenset[str] = frozenset()


def test_chaque_profil_livre_dit_ou_en_est_sa_vibration():
    """Même raison que pour l'amorçage : un réglage absent sans explication ne
    se distingue pas d'un réglage oublié.

    La dette D1 constate que la manette ne vibre NULLE PART. Tant que ce
    réglage n'est pas mesuré, le profil doit au moins dire qu'il manque, où il
    ira, et pourquoi rien n'y est écrit — sans quoi le prochain lecteur
    conclura que ces émulateurs vibrent tout seuls, exactement l'erreur que le
    plan des manettes a payée sur `steam_input`.

    LE TEST SE DÉSARME PROFIL PAR PROFIL, sur le modèle exact de celui de
    l'amorçage : celui qui déclare un état MESURÉ — `pose`, `vu`, `absent` —
    n'a plus rien à avouer, son champ porte l'état et `retro status` le
    relaie. Ceux qui restent en `inconnu` ou `a-relever` gardent l'exigence
    entière, et le commentaire change alors de rôle : il ne porte plus l'aveu,
    il porte la PROVENANCE — pourquoi rien n'est posé, quelle cible est
    SUPPOSÉE, ce qui reste à relever.

    Ce désarmement ne rend pas le test complaisant, et deux gardes voisines
    sont ce qui l'en empêche : `profils_qui_declarent_un_rumble_sans_le_poser`
    refuse un état posé sans réglage, et le chargement refuse un `vu` sans
    témoin humain daté.
    """
    for f in sorted(PROFILS.glob("*.toml")):
        if f.name in SANS_NOTE_DE_VIBRATION:
            continue
        if profiles.load_profile(f).input_rumble in profiles.RUMBLES_MESURES:
            continue
        commentaires = "\n".join(l for l in f.read_text(encoding="utf-8").splitlines()
                                 if l.lstrip().startswith("#")).lower()
        assert "vibration" in commentaires, (
            f"{f.name} : aucun commentaire ne dit où en est la vibration "
            "sur cet émulateur (dette D1)"
        )
        assert "d1" in commentaires, (
            f"{f.name} : la note de vibration ne renvoie pas à la dette D1, "
            "seul endroit où les trois maillons sont écrits"
        )
        assert "mesur" in commentaires, (
            f"{f.name} : la note de vibration ne dit pas que le réglage reste "
            "à mesurer — une clé de rumble recopiée d'une documentation est "
            "ignorée en silence, et la manette reste muette exactement comme "
            "si rien n'avait été écrit"
        )


# À quoi se reconnaît un réglage de vibration DANS un fragment de
# configuration. Les quatre marques couvrent les formes qu'un émulateur emploie
# pour nommer la chose — DuckStation écrit « LargeMotor » et « SmallMotor »,
# d'autres écrivent « rumble » ou « vibration ».
#
# C'est délibérément une reconnaissance LARGE : son rôle n'est pas de valider
# le nom d'une clé — ce nom, seul un relevé sur la machine peut le donner —
# mais d'empêcher qu'un profil déclare un état posé sans rien poser du tout.
MARQUES_DE_RUMBLE = ("motor", "rumble", "vibrat", "haptic")


def _reglages_de_vibration(profil) -> list[str]:
    """Les lignes d'amorçage de ce profil qui posent effectivement un rumble."""
    return [l.strip()
            for b in profil.bootstraps
            for l in (b.content + "\n" + b.enforced).splitlines()
            if any(m in l.lower() for m in MARQUES_DE_RUMBLE)]


def profils_qui_declarent_un_rumble_sans_le_poser(profils: dict) -> list[str]:
    """Ceux qui annoncent un réglage posé et n'en portent aucun.

    C'est la garde structurelle que la tâche 4 du plan D1 exige, et celle qui
    empêche `test_chaque_profil_livre_dit_ou_en_est_sa_vibration` de devenir
    tautologique : sans elle, il suffirait d'écrire `rumble = "pose"` dans un
    profil pour le dispenser de sa note d'aveu SANS avoir rien posé — le
    rapport annoncerait alors un réglage là où il n'y en a pas, et le symptôme
    au canapé serait rigoureusement le même qu'aujourd'hui.

    `vu` y est soumis au même titre que `pose` : on ne peut pas avoir senti
    vibrer ce que rien ne règle.
    """
    return [pid for pid, p in sorted(profils.items())
            if p.input_rumble in (profiles.RUMBLE_POSE, profiles.RUMBLE_VU)
            and not _reglages_de_vibration(p)]


def test_un_profil_qui_declare_un_rumble_pose_en_porte_effectivement_un():
    """La preuve MATÉRIELLE de l'état déclaré.

    Pour DuckStation, ce sont ses deux liaisons `LargeMotor` et `SmallMotor`,
    écrites par son propre assistant le 2026-08-29 et reposées à chaque
    lancement. La garde des deux liaisons qui existait déjà cesse d'être une
    vérification isolée : elle devient ce qui soutient le champ.
    """
    assert profils_qui_declarent_un_rumble_sans_le_poser(
        profiles.load_profiles(PROFILS)) == []


def test_declarer_un_rumble_pose_sans_rien_poser_rend_la_garde_rouge(tmp_path):
    """Le désarmement vérifié par MUTATION, comme le plan D1 l'exige.

    Un test qui ne casse pas sous cette mutation n'a rien gardé. On prend un
    profil livré qui n'a rien posé, on le fait mentir dans son champ, et la
    garde doit le nommer.
    """
    source = PROFILS / "cemu.toml"
    assert profiles.load_profile(source).input_rumble != profiles.RUMBLE_POSE
    menteur = tmp_path / "cemu.toml"
    menteur.write_text(
        source.read_text(encoding="utf-8").replace(
            'rumble      = "inconnu"',
            'rumble       = "pose"\n'
            "rumble_where = 'controllerProfiles, un fichier par manette'"),
        encoding="utf-8")
    assert profils_qui_declarent_un_rumble_sans_le_poser(
        {"cemu": profiles.load_profile(menteur)}) == ["cemu"], (
        "un profil peut déclarer un réglage de vibration posé sans en porter "
        "aucun : la garde ne garde rien"
    )


def test_aucun_profil_livre_ne_declare_une_vibration_vue_sans_temoin():
    """« Un témoin humain, ou rien. » Le chargement le refuse déjà ; ce test
    le dit sur les profils LIVRÉS, qui sont ce que la console reçoit.

    Ce qui se vérifie mécaniquement se vérifie — un état, une date. Que le
    témoignage nomme un jeu se lit : la formule est libre, l'absence ne l'est
    pas.
    """
    for pid, p in sorted(profiles.load_profiles(PROFILS).items()):
        if p.input_rumble != profiles.RUMBLE_VU:
            continue
        assert p.input_rumble_witness, (
            f"{pid} : déclare avoir été VU vibrer sans nommer de témoin"
        )


# --- Vita3K : la modale de privilèges, et le jeton qui la rend reposable ---

def _amorcage_vita(fin: str):
    """LE bloc d'amorçage de Vita3K dont la cible se termine par `fin`.

    Vita3K en a DEUX, dans deux fichiers et deux formats : les prendre par
    leur rang les échangerait silencieusement le jour où l'ordre du profil
    change, et le test vérifierait alors la mauvaise modale.
    """
    trouves = [b for b in profiles.load_profiles(PROFILS)["vita3k"].bootstraps
               if b.target.endswith(fin)]
    assert len(trouves) == 1, (
        f"vita3k.toml : {len(trouves)} bloc(s) [[bootstrap]] visent « {fin} », "
        "il en faut exactement un"
    )
    return trouves[0]


def test_vita3k_impose_la_modale_de_privileges():
    """Mesuré le 2026-08-29 : Vita3K ouvre à CHAQUE lancement un avertissement
    de privilèges élevés qu'aucune manette ne ferme, et toute la console tourne
    sous le compte super-utilisateur — la modale revient donc à chaque partie.

    IMPOSÉE et non posée une fois : la cible vit sous le dossier
    d'installation, que « retro install » efface à chaque montée de version, et
    la case se recoche d'un clic dans l'interface. Une préférence « posée une
    fois » ne la reposerait jamais sur une console déjà jouée.
    """
    b = _amorcage_vita("gui-configs\\CurrentSettings.ini")
    assert b.target.startswith(profiles.JETON_INSTALL), b.target
    assert ("MainWindow", "warnAdminPrivileges") in _cles_ini(b.enforced)
    # Et NULLE PART dans le régime « posé une fois » : le réglage serait
    # décidé à deux endroits, et rien ne dirait lequel gagne.
    assert ("MainWindow", "warnAdminPrivileges") not in _cles_ini(b.content)


def test_vita3k_impose_la_modale_des_polices():
    """La SECONDE modale de Vita3K, et elle ne vit ni dans le même fichier ni
    dans le même format que la première.

    LA CLÉ ET SA SOURCE — lue dans le CODE, jamais dans une documentation ni
    dans les chaînes du binaire, qui ne donnent que des libellés d'interface :

        vita3k/config/include/config/config.h
            code(bool, "warn-missing-firmware", true, warn_missing_firmware)
        vita3k/gui-qt/src/main_window.cpp
            confirm_missing_firmware_warning fait
            emuenv.cfg.warn_missing_firmware = false; puis serialize_config(…)

    Le défaut est `true` : ne rien poser laisse la modale sortir à chaque
    partie. Et le fichier est un YAML — une valeur écrite en INI y serait
    ignorée en silence, ce qui est indiscernable de l'absence de valeur.
    """
    b = _amorcage_vita("config.yml")
    assert b.target.startswith(profiles.JETON_INSTALL), b.target
    impose = profiles.cles_de(b.target, b.enforced)
    assert ("", "warn-missing-firmware") in impose, (
        "vita3k.toml n'impose pas « warn-missing-firmware », le nom exact lu "
        "dans vita3k/config/include/config/config.h — "
        "code(bool, \"warn-missing-firmware\", true, warn_missing_firmware). "
        f"Imposé aujourd'hui : {impose}"
    )
    assert ("", "warn-missing-firmware") not in profiles.cles_de(
        b.target, b.content)


def test_vita3k_garde_sa_configuration_entre_deux_lancements():
    """`overwrite_config` vaut VRAI par défaut — `add_flag("!--keep-config,!-w")`
    dans vita3k/config/src/config.cpp — et `init_config` finit par
    `serialize_config`. Sans `--keep-config`, Vita3K RÉGÉNÈRE son config.yml à
    chaque partie : l'en-tête que la console vient de poser disparaît, et la
    fusion le repose, donc chaque lancement dépose une sauvegarde de plus.
    """
    vita = profiles.load_profiles(PROFILS)["vita3k"]
    lignes = [s.launch for s in vita.systems]
    assert all("--keep-config" in l for l in lignes), lignes


def test_aucun_profil_livre_ne_porte_de_jeton_inconnu():
    """Un jeton non reconnu n'est pas substitué : il arrive TEL QUEL dans un
    chemin Windows, où il crée un dossier littéralement nommé « {…} ».
    L'émulateur n'y lit jamais rien, et rien ne le dit — la panne muette
    exemplaire. Le validateur refuse un jeton inconnu en tête de cible ; ce
    test regarde la cible ENTIÈRE, où le validateur ne va pas."""
    fautifs = []
    for pid, p in sorted(profiles.load_profiles(PROFILS).items()):
        for b in p.bootstraps:
            for jeton in re.findall(r"\{[^}]*\}", b.target):
                if jeton not in profiles.JETONS_CIBLE:
                    fautifs.append((pid, jeton, b.target))
    assert fautifs == [], (
        "jetons de cible inconnus (les jetons connus sont "
        f"{', '.join(profiles.JETONS_CIBLE)}) : {fautifs}")


# --- RPCS3 : les huit modales de son dossier de dialogue -------------------
#
# LA LISTE VIENT DE LA SOURCE, PAS DE LA DETTE. D7 écrivait « sept boîtes de
# dialogue » dans son titre et en énumérait huit dans son corps : le compte de
# la phrase n'est donc pas un fait. Relevé le 2026-08-29 dans
# rpcs3/rpcs3qt/gui_settings.h, où chaque modale est un `gui_save` du groupe
# `main_window` — le nom du groupe est celui de la constante
# `const QString main_window = "main_window";`, et c'est lui que QSettings écrit
# entre crochets, pas le libellé de la fenêtre.
#
# HUIT clés, et huit seulement : ce sont TOUTES celles du groupe dont le défaut
# est `true`. Le groupe en porte d'autres qui leur ressemblent et qui sont
# écartées à dessein — `infoBoxSkipVersion` est une chaîne vide et non un
# booléen, `recentGamesFrozen` et `mw_titleBarsVisible` sont déjà `false` par
# défaut. Imposer `false` sur une clé déjà fausse serait du bruit qui se lit
# comme un réglage, et masquerait le jour où un vrai défaut changerait.
#
# L'ordre est celui de la déclaration dans gui_settings.h : une liste gelée se
# relit contre sa source, et la réordonner rendrait cette relecture pénible.
RPCS3_MODALES = (
    # gui_save ib_pkg_success — true
    ("main_window", "infoBoxEnabledInstallPKG"),
    # gui_save ib_pup_success — true. C'est CELLE-CI qui laissait RPCS3 ouvert
    # après l'installation du firmware : la fenêtre de succès attend un clic
    # qu'aucune manette ne donne.
    ("main_window", "infoBoxEnabledInstallPUP"),
    # gui_save ib_show_welcome — true
    ("main_window", "infoBoxEnabledWelcome"),
    # gui_save ib_confirm_exit — true
    ("main_window", "confirmationBoxExitGame"),
    # gui_save ib_confirm_boot — true. Celle-ci s'interpose à CHAQUE LANCEMENT
    # DE JEU : sans elle, aucun jeu ne démarre depuis le canapé.
    ("main_window", "confirmationBoxBootGame"),
    # gui_save ib_obsolete_cfg — true
    ("main_window", "confirmationObsoleteCfg"),
    # gui_save ib_same_buttons — true
    ("main_window", "confirmationSameButtons"),
    # gui_save ib_restart_hint — true
    ("main_window", "confirmationRestart"),
)


def _amorcage_visant(pid: str, fin: str):
    """L'entrée [[bootstrap]] d'un profil livré dont la cible finit par `fin`."""
    cibles = [b for b in profiles.load_profiles(PROFILS)[pid].bootstraps
              if b.target.endswith(fin)]
    assert len(cibles) == 1, (
        f"{pid} : {len(cibles)} entrée(s) [[bootstrap]] visant « {fin} », "
        "attendu exactement une")
    return cibles[0]


def test_rpcs3_impose_ses_modales():
    """Huit modales, gelées, et l'écart se voit en revue.

    Chacune est une fenêtre qu'AUCUNE MANETTE NE FERME : sur une console sans
    clavier, elle ne se distingue pas d'un jeu qui ne démarre pas. En retirer
    une, c'est rendre un lancement muet ; en ajouter une, c'est reprendre au
    propriétaire un réglage qu'il croyait sien. Les deux doivent se voir ici.

    IMPOSÉES et non posées une fois : la case se recoche d'un clic dans
    l'interface de RPCS3, et le fichier existe déjà sur une console jouée, où
    le régime « si-absent » passerait son chemin sans un mot.
    """
    b = _amorcage_visant("rpcs3", "CurrentSettings.ini")
    assert b.target.startswith(profiles.JETON_INSTALL), b.target
    assert tuple(_cles_ini(b.enforced)) == RPCS3_MODALES
    # Et NULLE PART dans le régime « posé une fois » : le réglage serait décidé
    # à deux endroits, et rien dans le profil ne dirait lequel gagne.
    poses = set(_cles_ini(b.content)) & set(RPCS3_MODALES)
    assert poses == set(), poses


# --- RPCS3 : le gestionnaire de manette, posé en bloc ----------------------
#
# LE FICHIER ENTIER, GELÉ LIGNE À LIGNE. Trois lignes suffisent parce que
# `xinput_pad_handler::init_config()` renseigne les vingt-quatre `.def` puis
# appelle `from_default()` : RPCS3 pose lui-même toute la mappe dès que le
# gestionnaire est choisi. Sans le fichier, `cfg_player` vaut
# `pad_handler::null` (Emu/Io/pad_config.h) — ce n'est pas une liaison fausse,
# c'est l'ABSENCE de manette.
#
# ⚠ `Handler: XInput` EST UN ARBITRAGE, DATÉ ET RÉVERSIBLE — PAS UN FAIT
# MESURÉ SUR L'ÉMULATEUR. Rendu le 2026-08-29 par la conduite de projet, entre
# D7 qui prescrivait XInput (vu fonctionner : le propriétaire a confirmé que
# les contrôles répondent) et D4 qui a relevé dans la source que `b_has_motion`
# reste faux sous XInput, quel que soit le pad — donc que ce choix interdit le
# mouvement. XInput l'emporte parce qu'il est la seule des deux valeurs qu'on
# ait vue fonctionner, que `xinput_pad_handler.cpp` pose `b_has_rumble = true`
# (il ne bloque donc pas D1), et que basculer sans mesure reviendrait à
# déboguer deux inconnues à la fois. Ce qui n'a JAMAIS été mesuré ici :
# `Handler: SDL`. Le jour où D4 l'aura mesuré — un bouton VU répondre, rien de
# moins — cette ligne change, et le geste de sortie est écrit dans le profil.
#
# Les deux autres lignes, elles, sont des faits de source :
#   - « XInput » avec ses deux majuscules — pad_config_types.cpp,
#     `case pad_handler::xinput: return "XInput";` ;
#   - « Device » CITÉ, parce qu'en YAML « # » ouvre un commentaire :
#     `XInput Pad #1` non quoté devient `XInput Pad`, qui ne désigne rien. Le
#     nom vient de xinput_pad_handler.cpp, `m_name_string = "XInput Pad #"`.
#
# FOUR PLAYERS since 2026-09-26, read at the pinned revision (6567a5a2):
# seven `cfg_player` all defaulting to `pad_handler::null` in
# Emu/Io/pad_config.h, and four pads "XInput Pad #1" to "#4" in
# xinput_pad_handler.cpp (`XUSER_MAX_COUNT`, `std::to_string(i + 1)`). Player
# N targets XInput index N-1, which only holds because Apollo pins four
# identical Xbox 360 pads.
RPCS3_MANETTE = tuple(
    ligne
    for n in range(1, 5)
    for ligne in (f"Player {n} Input:",
                  "Handler: XInput",
                  f'Device: "XInput Pad #{n}"')
)


def test_rpcs3_pose_son_gestionnaire_de_manette_en_bloc():
    """Posé UNE FOIS, jamais imposé — et les deux moitiés comptent.

    `enforced` vide, parce que le reposer à chaque lancement serait ÉCRASER un
    fichier que RPCS3 réécrit lui-même quand on configure un pad dans son
    interface : toute liaison faite là disparaîtrait sans un mot. Le
    propriétaire a autorisé « seulement les clés que la console doit imposer »
    dans un INI qu'on FUSIONNE ; un remplacement intégral d'un YAML serait une
    autorisation neuve, qu'il n'a pas donnée.

    Et `content` gelé à la chaîne près : c'est la forme, et elle seule, qui
    fait la différence entre une manette qui répond et un fichier d'apparence
    posé qui ne fait rien.
    """
    b = _amorcage_visant("rpcs3", "Default.yml")
    assert b.target.startswith(profiles.JETON_INSTALL), b.target
    assert b.enforced == "", (
        "rpcs3.toml : Default.yml n'est plus posé en bloc mais IMPOSÉ. La "
        "fusion ne parle qu'INI et écraserait un YAML ; et même si elle le "
        "lisait, reposer ce fichier à chaque lancement effacerait les "
        "liaisons que le propriétaire aurait faites dans l'interface.")
    actives = _lignes_actives(b.content)
    assert tuple(actives) == RPCS3_MANETTE, actives
    # Redit ici, hors du tuple, parce que c'est CE piège-là qui produirait un
    # fichier lisible, posé, et sans effet : sans les guillemets, YAML coupe
    # sur « # » et le périphérique s'appelle « XInput Pad », qui n'existe pas.
    assert 'Device: "XInput Pad #1"' in b.content


def test_rpcs3_dit_comment_sortir_du_regime_si_absent():
    """La contrepartie de l'arbitrage du 2026-08-29, et elle est obligatoire.

    « si-absent » copie des octets et ne réécrit JAMAIS. Le jour où D4 voudra
    `Handler: SDL`, le fichier existera déjà, rien ne le remplacera, et la
    bascule échouera EN SILENCE — le défaut exact que ce mécanisme existe pour
    éviter. Le geste de sortie doit donc être écrit là où on le cherchera : à
    côté de la valeur, dans le profil.
    """
    texte = (PROFILS / "rpcs3.toml").read_text(encoding="utf-8")
    commentaires = "\n".join(l for l in texte.splitlines()
                             if l.lstrip().startswith("#"))
    assert "supprimer" in commentaires.lower(), (
        "rpcs3.toml : le profil ne dit pas COMMENT sortir du régime "
        "« si-absent ». Sans le geste — supprimer le fichier — la bascule "
        "vers un autre gestionnaire ne se ferait jamais, sans un mot.")
    assert "Default.yml" in commentaires
    assert "sdl" in commentaires.lower(), (
        "rpcs3.toml : le geste de sortie ne dit pas vers quoi on sort. "
        "L'arbitrage du 2026-08-29 est réversible et nomme sa réversion : "
        "Handler: SDL, dette D4.")
    assert "d4" in commentaires.lower()


# --- le lanceur C# lit-il ce que le plan écrit ? ---------------------------
#
# Ce dépôt n'a AUCUN cadre de test C#. La seule chose vérifiable depuis ici est
# donc mécanique — mais c'est la vérification qui compte : un lanceur qui ne
# lit pas une clé du plan ne PROTESTE PAS, il l'ignore. Les lignes d'amorçage
# d'un plan tout neuf ne produisent alors aucun amorçage, aucune erreur, et
# `retro status` annonce « pas encore amorcé » après cinquante lancements.
# C'est très exactement l'état du jour de la livraison.

def _cles_de_plan(bootstraps) -> list[str]:
    """Les noms de clé qu'un plan porte, l'indice réduit à son préfixe."""
    from retro import launcher
    profil = profiles.load_profiles(PROFILS)["duckstation"]
    texte = launcher.plan_systeme(
        "duckstation", profil.systems[0], "D:\\E\\d.exe", "D:\\E",
        "D:\\E\\_launcher\\systems", bootstraps=bootstraps)
    noms = []
    for ligne in texte.splitlines():
        if ligne.startswith("#") or "=" not in ligne:
            continue
        cle = ligne.split("=", 1)[0]
        # DEUX formes indicées, et la seconde a été ajoutée le 2026-08-30 :
        # « bootstrap_target.1 », que le lanceur compose en « prefixe + n », et
        # « bootstrap_langue.1.french », qu'il compose en « prefixe + n + "." +
        # langue ». Les deux se réduisent à leur préfixe, parce que c'est le
        # préfixe — et lui seul — qui apparaît en littéral dans la source C#.
        #
        # SANS la seconde forme, cette garde criait sur soixante-quatre clés
        # parfaitement lues (mesuré le 2026-08-30, à la pose des deux premières
        # tables de langues). Une garde qui crie à tort est une garde qu'on
        # finit par désarmer : c'est la corriger, ici, ou la perdre.
        # UNE seule règle pour les DEUX formes indicées, et elle réduit
        # toujours au PRÉFIXE — c'est lui, et lui seul, qui apparaît en
        # littéral dans la source C# ; le reste, le lanceur le compose.
        #
        #   bootstrap_target.1          -> bootstrap_target.
        #   bootstrap_langue.1.french   -> bootstrap_langue.
        #
        # La seconde forme a été ajoutée le 2026-08-30, à la pose des deux
        # premières tables de langues : sans elle, cette garde criait sur
        # soixante-quatre clés parfaitement lues. Une garde qui crie à tort
        # est une garde qu'on finit par désarmer.
        noms.append(re.sub(r"\.\d+(\.[a-z]+)?$", ".", cle))
    return sorted(set(noms))


def test_le_lanceur_lit_chaque_cle_d_amorcage_que_le_plan_ecrit():
    """Une clé écrite et jamais lue est une fonctionnalité inerte, SANS UN MOT.
    Le contrat entre `plan_systeme` et `retro-launch.cs` n'a pas d'autre
    gardien : les deux moitiés vivent dans deux langages, et seule celle-ci est
    testable."""
    from retro import launcher
    source = (launcher.SOURCES / launcher.SOURCE).read_text(
        encoding="utf-8-sig")
    deux = profiles.load_profiles(PROFILS)["duckstation"].bootstraps * 2
    manquantes = [c for c in _cles_de_plan(deux)
                  if c.startswith("bootstrap") and f'"{c}' not in source]
    assert manquantes == [], (
        "retro-launch.cs ne lit pas ces clés que le plan écrit — elles seraient "
        f"ignorées en silence, à chaque lancement : {manquantes}"
    )


# --- D11 : la marque de fusion est un COMMENTAIRE, et il s'efface ----------
#
# FAIT RAPPORTÉ, DATÉ, NON REJOUABLE ICI. Mesuré sur la console le 2026-08-29
# et consigné en fin de D2 : DuckStation réécrit son settings.ini à une
# fermeture propre depuis son interface et en EFFACE TOUS LES COMMENTAIRES —
# 2187 octets devenus 985. Les clés survivent ; les commentaires, non. Ce dépôt
# n'a ni console ni compilateur C# : cette mesure ne se rejoue pas d'ici, et
# elle est prise pour acquise.
#
# Ce que cela cassait : `Fusionner` retire les marques à la lecture et les
# repose à l'écriture, et l'appelant décidait « déjà conforme » en comparant le
# texte fusionné au texte existant. Les marques effacées, les deux diffèrent
# TOUJOURS — une sauvegarde horodatée et une réécriture à chaque lancement,
# alors que pas une clé n'a bougé. La conformité doit donc se juger sur les
# CLÉS, jamais sur les marques qui les commentent.

# ---------------------------------------------------------------------------
# D4 — le recensement de ce qui dépend du type de manette, et sa garde.
#
# Ce bloc est le RECENSEMENT lui-même, tenu par des assertions plutôt que par
# de la prose : le jour où Apollo annoncera une DualShock au lieu d'un Xbox
# 360, ce sont ces valeurs-là qui décideront si la console reste jouable.
#
# TROIS FAITS, MESURÉS LE 2026-08-29, et leur source :
#
# 1. AUCUNE SUBSTITUTION D'IDENTIFIANT N'EXISTE. Les seuls jetons substitués
#    sont `{render_config}` (retro/launcher.py) et `{render}`, `{rom}`,
#    `{width}`, `{height}`, `{scale}` (retro-launch.cs) — tous de rendu. Il
#    n'y a ni `{pad1}`, ni GUID, ni index substitué nulle part. Les tâches 2 à
#    4 du plan des manettes n'ont jamais été faites : il n'y a rien à
#    préserver, tout à construire, et d'ici là la seule protection possible
#    est d'EMPÊCHER qu'un identifiant figé entre dans les données livrées.
# 2. `SDL-0`, VINGT-SEPT FOIS DANS duckstation.toml, EST TOLÉRÉ. C'est un
#    INDEX d'énumération, pas un GUID : il ne dépend pas du VID/PID, donc pas
#    du type de pad (FRAGILITÉ 1 de ce profil, relevée sur le binaire). Ce qui
#    le casse est un pad DE PLUS énuméré avant celui d'Apollo — c'est le
#    premier problème que `retro status` nomme désormais, pas celui-ci.
# 3. `Device: "XInput Pad #1"` DE RPCS3 EST HORS DE PORTÉE DE TOUTE GARDE.
#    Il a été posé À LA MAIN sur la console le 2026-08-29 (dette D7), dans un
#    `Default.yml` qu'aucun fichier versionné ne repose. rpcs3.toml n'en parle
#    qu'en COMMENTAIRE. C'est donc le premier identifiant qui mourra à la
#    bascule, et rien dans le dépôt ne pourra l'en empêcher : la seule chose
#    qu'on puisse faire est de l'écrire, ce que fait ce recensement.
#
# La forme d'un identifiant de périphérique, et pourquoi le seuil est en
# CHIFFRES HEXADÉCIMAUX plutôt qu'en motif exact : un GUID SDL s'écrit
# canoniquement `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx` (32 chiffres), mais les
# émulateurs le recopient sous des découpages qui leur sont propres — celui
# que l'émulateur personnel écrit, `0-00000003-045e-0000-8e02-000000007200`,
# en porte 33 sur six groupes. Une garde calquée sur UN découpage laisserait
# passer les autres. On normalise donc en retirant les tirets, et tout jeton
# hexadécimal d'au moins 32 chiffres est un identifiant.
LONGUEUR_IDENTIFIANT = 32

# Un GUID SDL canonique, cité ici pour que la garde ci-dessous prouve qu'elle
# DÉTECTE quelque chose. Sans cette preuve, une expression régulière fautive
# rendrait le test vert sur tout l'arbre sans rien surveiller.
GUID_EXEMPLE = "030000005e0400008e02000010010000"
GUID_EXEMPLE_DECOUPE = "0-00000003-045e-0000-8e02-000000007200"


def _identifiants_de_peripherique(texte: str) -> list[str]:
    """Les jetons de `texte` qui ont la forme d'un identifiant de manette."""
    trouves = []
    for jeton in re.findall(r"[0-9a-fA-F-]{20,}", texte):
        chiffres = jeton.replace("-", "")
        if (chiffres and len(chiffres) >= LONGUEUR_IDENTIFIANT
                and all(c in "0123456789abcdefABCDEF" for c in chiffres)):
            trouves.append(jeton)
    return trouves


def _empreintes_bios_declarees(fichier: pathlib.Path) -> set[str]:
    """Les MD5 de BIOS que CE profil déclare, lus dans sa structure.

    Une empreinte MD5 fait trente-deux chiffres hexadécimaux : elle a la forme
    exacte d'un GUID SDL compact, et la garde ci-dessous la prendrait pour un
    identifiant de manette. On ne l'exclut donc PAS par une heuristique de
    texte — « la ligne contient md5 » se contourne d'une ligne coupée — mais
    en relisant les empreintes que le profil déclare vraiment. Une valeur qui
    n'est pas déclarée comme empreinte reste fautive, où qu'elle soit écrite.
    """
    declarees = set()
    for s in profiles.load_profile(fichier).systems:
        for b in s.bios:
            empreinte = b.get("md5")
            if isinstance(empreinte, str):
                declarees.add(empreinte.lower())
    return declarees


def test_aucun_profil_livre_ne_fige_un_identifiant_de_peripherique():
    """Un GUID figé dans un profil est la panne que D4 existe pour empêcher.

    Changer le type de pad change le VID/PID, donc le GUID SDL. Une liaison
    qui ne correspond à aucun périphérique est ignorée EN SILENCE : la console
    redeviendrait muette PARTOUT, sans un message, sans une ligne de journal,
    et le symptôme serait identique à celui d'un fichier vide.

    Et la substitution qui devrait fournir cet identifiant au lancement
    N'EXISTE PAS (fait 1 du recensement ci-dessus). Tant qu'elle n'existe pas,
    la seule protection est de refuser l'entrée.
    """
    # D'ABORD la preuve que la garde détecte : les deux découpages connus.
    assert _identifiants_de_peripherique(GUID_EXEMPLE), (
        "la garde ne reconnaît plus un GUID SDL compact : elle serait verte "
        "sur tout l'arbre sans rien surveiller")
    assert _identifiants_de_peripherique(GUID_EXEMPLE_DECOUPE), (
        "la garde ne reconnaît plus le découpage que l'émulateur personnel "
        "écrit — c'est très exactement la forme qu'un relevé recopierait")
    # ENSUITE que l'index de DuckStation n'en est pas un, et reste accepté.
    assert _identifiants_de_peripherique("Cross = SDL-0/A") == [], (
        "la garde prend « SDL-0 » pour un identifiant. C'est un INDEX "
        "d'énumération, pas un GUID : il ne dépend pas du VID/PID et survit "
        "au changement de type de pad")

    fautifs = []
    for f in sorted(PROFILS.glob("*.toml")):
        for jeton in _identifiants_de_peripherique(f.read_text(encoding="utf-8")):
            if jeton.lower() in _empreintes_bios_declarees(f):
                continue
            fautifs.append(f"{f.name} : {jeton}")
    assert fautifs == [], (
        "ces profils figent ce qui ressemble à un identifiant de "
        "périphérique : " + " | ".join(fautifs) + ". Un tel identifiant "
        "dépend du VID/PID, donc du type de manette qu'Apollo annonce, et "
        "aucune substitution ne le remplace au lancement — ce mécanisme n'a "
        "jamais été écrit. Le jour où le pad change, la liaison est ignorée "
        "en silence. L'index « SDL-0 » de DuckStation, lui, est toléré : il "
        "ne dépend d'aucun VID/PID."
    )


def test_le_recensement_des_valeurs_figees_par_le_type_de_pad_ne_bouge_pas():
    """Deux valeurs sont déjà figées, et le recensement doit les NOMMER.

    Elles ne sont pas au même endroit ni dans le même état, et c'est tout
    l'intérêt de les compter ici :

    - les vingt-sept `SDL-0` de DuckStation sont dans le dépôt, sous garde, et
      SURVIVENT à la bascule (index, pas GUID) ;
    - le `Device: "XInput Pad #1"` de RPCS3 est HORS du dépôt — posé à la main
      dans un `Default.yml` que rien ne repose (D7). rpcs3.toml ne le porte
      qu'en commentaire, donc aucune garde ne le protège, et il MEURT à la
      bascule sans qu'un mot soit dit.
    """
    duck = (PROFILS / "duckstation.toml").read_text(encoding="utf-8")
    liaisons = [l for l in duck.splitlines()
                if "SDL-0" in l and not l.lstrip().startswith("#")]
    assert len(liaisons) == 27, (
        f"DuckStation porte {len(liaisons)} liaisons « SDL-0 » et non 27. "
        "Ce nombre est le recensement : s'il change, c'est que quelqu'un a "
        "touché aux liaisons imposées, et la tâche 7 de D4 — confirmer que "
        "cet index survit à la bascule — ne porte plus sur le même objet."
    )
    rpcs3 = (PROFILS / "rpcs3.toml").read_text(encoding="utf-8")
    porteuses = [l for l in rpcs3.splitlines() if "XInput Pad" in l]
    assert porteuses, "rpcs3.toml ne dit plus rien de son Device posé à la main"
    # UNE EXCEPTION, ET ELLE EST NOMMÉE. Ce garde a été écrit en supposant que
    # ce Device ne vivrait jamais que dans un commentaire. Depuis, D7 le POSE,
    # dans le fragment `si-absent` du bloc [[bootstrap]] qui vise Default.yml,
    # et c'est un ARBITRAGE rendu le 2026-08-29, pas un oubli : XInput est la
    # seule des deux valeurs qu'on ait vue faire répondre une manette, et
    # `xinput_pad_handler.cpp` pose `b_has_rumble = true`, donc le choix ne
    # coûte que le mouvement — jamais la vibration.
    #
    # Ce que ce garde continue de protéger, et qui est l'essentiel : que la
    # valeur ne se glisse nulle part AILLEURS. Elle n'a le droit d'exister
    # qu'en commentaire, ou dans ce fragment-là, dont le profil écrit le geste
    # de sortie (supprimer le fichier, puis relancer un jeu) — sans quoi la
    # bascule de D4 échouerait en silence, `si-absent` ne réécrivant jamais.
    posees = [l.strip() for l in porteuses if not l.lstrip().startswith("#")]
    assert posees == [f'Device: "XInput Pad #{n}"' for n in range(1, 5)], (
        "rpcs3.toml pose « XInput Pad #1 » ailleurs que dans le fragment de "
        f"son [[bootstrap]], ou sous une autre forme — reçu {posees}. Cette "
        "valeur dépend du gestionnaire, donc du type de pad : posée hors de "
        "l'exception nommée ci-dessus, elle mourrait à la bascule en silence."
    )


def _bloc_dette_d4(fichier: pathlib.Path) -> str:
    """Le bloc de commentaires « DETTE D4 » d'un profil, tel qu'il est écrit."""
    lignes = fichier.read_text(encoding="utf-8").splitlines()
    debut = next((n for n, l in enumerate(lignes) if "DETTE D4" in l), None)
    assert debut is not None, f"{fichier.name} : plus de bloc « DETTE D4 »"
    bloc = []
    for l in lignes[debut:]:
        if not l.lstrip().startswith("#"):
            break
        bloc.append(l.lstrip().lstrip("#").strip())
    # Recollé en UNE ligne, en minuscules : une phrase de ce bloc court sur
    # deux lignes de commentaire, et un test qui chercherait sa forme brute
    # deviendrait vert ou rouge selon la largeur de la colonne — c'est-à-dire
    # sur autre chose que ce qu'il prétend vérifier.
    return " ".join(bloc).lower()


def test_le_bloc_dette_d4_de_vita3k_ne_promet_pas_une_substitution_absente():
    """Ce bloc annonçait « l'identifiant SDL substitué AU LANCEMENT par
    retro/launcher.py » comme un mécanisme existant. IL N'EXISTE PAS.

    Vérifié le 2026-08-29 : les seuls jetons substitués dans tout le dépôt
    sont `{render_config}` côté Python et `{render}`, `{rom}`, `{width}`,
    `{height}`, `{scale}` côté lanceur — tous de rendu. Aucun jeton de
    manette nulle part.

    C'est la pire espèce d'erreur de documentation : elle décrit une
    protection. Le prochain lecteur écrit un gabarit d'entrée en croyant que
    la substitution le sauvera du changement de type de pad, et la console
    devient muette exactement comme si rien n'avait été fait. Un bloc qui
    promet une garantie inexistante est plus dangereux qu'un bloc absent.
    """
    bloc = _bloc_dette_d4(PROFILS / "vita3k.toml")
    assert "substitué au lancement" not in bloc, (
        "vita3k.toml annonce toujours la substitution d'identifiant comme "
        "existante. Elle n'a jamais été écrite : les tâches 2 à 4 du plan des "
        "manettes n'ont pas été exécutées."
    )
    # Ce que le bloc doit dire À LA PLACE, et qui est vrai.
    assert "n'existe pas" in bloc, (
        "le bloc ne DIT PAS que le mécanisme de substitution n'existe pas — "
        "un lecteur qui ne trouve rien conclura qu'il a mal cherché")
    assert "disable-motion" in bloc, (
        "le bloc ne dit pas que le mouvement de Vita3K ne se règle par AUCUNE "
        "clé : « disable-motion » vaut déjà false, son défaut utile "
        "(vita3k/config/include/config/config.h). Sans ça, la tâche que ce "
        "bloc annonce est un travail qui n'a pas lieu d'être.")
    assert "tactile" in bloc, (
        "le bloc a perdu l'écran tactile avant et le pavé arrière de la "
        "Vita : un manque distinct du gyroscope, traité nulle part")


def test_le_vocabulaire_des_types_de_pad_ne_se_rallonge_pas_tout_seul():
    """Gelé, exactement comme INTERDITS et pour la même raison.

    Un type de pad ajouté sans y penser serait un type que la table vid:pid de
    `status` ne connaît pas : la discordance ne serait jamais détectée, et le
    filet de D4 passerait pour vert en ne comparant plus rien. L'ajout doit se
    faire ici ET dans la table, ou pas du tout.
    """
    assert profiles.PADS_CONNUS == ("x360", "ds4")


def test_les_deux_profils_au_releve_clos_disent_sous_quel_pad_il_a_ete_fait():
    """Les seuls relevés du dépôt ont été faits sous un Xbox 360, et ils ne
    valent que sous lui.

    Deux sources concordantes, le 2026-08-29 : Apollo annonce « Gamepad 0 will
    be Xbox 360 controller (default) » dans son journal, et l'invité porte le
    VID/PID d'une manette Xbox 360 filaire, 045e:028e. Le jour où ce sera une
    DualShock, ce champ deviendra faux, et c'est précisément ce que
    `retro status` doit pouvoir dire.
    """
    charges = profiles.load_profiles(PROFILS)
    clos = {pid for pid, p in charges.items()
            if p.input_mapping == profiles.MAPPING_RELEVE}
    assert clos == {"duckstation", "rpcs3"}, (
        f"les profils au relevé clos ont changé : {sorted(clos)}. Le champ "
        "'pad_releve' est exigé de chacun d'eux — et de ceux-là seulement.")
    for pid in sorted(clos):
        assert charges[pid].input_pad_releve == "x360", (
            f"{pid} ne dit pas sous quel pad son relevé a été fait")


def test_rpcs3_dit_que_son_gestionnaire_ne_survivra_pas_a_la_bascule():
    """C'est la seule ligne du dépôt qui reliera la panne à sa cause.

    Mesuré dans la source de RPCS3 le 2026-08-29 : son gestionnaire XInput et
    le nom de périphérique qui va avec dépendent du gestionnaire, pas d'un
    index — le nom vient de `m_name_string` dans `xinput_pad_handler.cpp`. Le
    fichier qui les porte a été posé À LA MAIN sur la console (D7) : aucune
    garde du dépôt ne le voit, rien ne le repose, et il mourra à la bascule
    sans qu'un mot soit dit.

    Contrairement à DuckStation, dont les vingt-sept liaisons ne portent qu'un
    index et survivent. Les deux cas se ressemblent et n'ont pas le même sort ;
    sans cette note, personne ne saura lequel il lit.
    """
    texte = (PROFILS / "rpcs3.toml").read_text(encoding="utf-8")
    commentaires = "\n".join(l for l in texte.splitlines()
                             if l.lstrip().startswith("#")).lower()
    assert "bascule" in commentaires, (
        "rpcs3.toml ne dit pas ce que le changement de type de pad fera de "
        "son gestionnaire")
    assert "handler" in commentaires and "xinput" in commentaires, (
        "rpcs3.toml ne nomme pas le gestionnaire qui ne survivra pas")
    assert "silence" in commentaires, (
        "rpcs3.toml ne dit pas que la panne sera SILENCIEUSE — c'est la "
        "moitié de l'information : une panne annoncée se corrige, celle-ci "
        "se confondra avec « rien ne marche depuis toujours »")


# --- le lanceur écrit le témoin des manettes -------------------------------
#
# Il n'existe AUCUN cadre de test C# dans ce dépôt, et aucun compilateur C# sur
# l'hôte. Ce que ces tests peuvent prouver est donc borné, et il vaut mieux le
# dire que le laisser croire : ils vérifient que la source PORTE le mécanisme
# et respecte les contrats testables depuis Python — le nom du fichier, le
# format de date, l'absence de référence d'assemblage nouvelle. Ils ne
# prouvent NI que le code compile, NI qu'il énumère correctement une manette.
# Cela se mesure sur la console, et le plan dit comment (tâche 6).


def _source_lanceur() -> str:
    from retro import launcher
    return (launcher.SOURCES / launcher.SOURCE).read_text(encoding="utf-8-sig")


def test_le_lanceur_parle_le_dialecte_de_chaque_cible_qu_il_fusionne():
    """La fusion du lanceur ne parlait qu'INI, et son défaut était MUET : sa
    `CleDe` exige un « = » et rend null sans lui, donc une ligne
    « warn-missing-firmware: false » apportée à un YAML n'aurait posé aucune
    clé, sans un message, et la modale serait restée là.

    Le contrôle porte sur les cibles du régime FUSION seulement : le régime
    « si-absent » copie des octets et ne lit jamais le contenu, donc il n'a
    besoin d'aucun dialecte.
    """
    source = _source_lanceur()
    manquants = sorted({
        pathlib.PureWindowsPath(b.target).suffix.lower()
        for p in profiles.load_profiles(PROFILS).values()
        for b in p.bootstraps
        if b.enforced
        and f'"{pathlib.PureWindowsPath(b.target).suffix.lower()}"' not in source
    })
    assert manquants == [], (
        "retro-launch.cs ne connaît pas ces extensions de cible, qu'un profil "
        "livré lui donne pourtant à FUSIONNER. Sa fusion les traiterait en "
        "INI : aucune clé posée, aucun message, le réglage jamais imposé — "
        f"{manquants}"
    )


def test_le_lanceur_ne_pose_aucune_marque_de_ligne_dans_un_yaml():
    """Deux raisons, et il faut les deux pour comprendre la décision :

    · `MARQUE_FUSION` commence par « ; », qui n'est PAS un commentaire en
      YAML — la marque corromprait le fichier ;
    · Vita3K RÉGÉNÈRE son config.yml à chaque lancement (`serialize_config`,
      appelée par `init_config`, `vita3k/config/src/config.cpp`) et yaml-cpp
      n'émet aucun commentaire : la marque disparaîtrait à chaque partie, la
      fusion la reposerait, et chaque lancement déposerait une sauvegarde de
      plus — l'inverse exact de ce que l'idempotence garantit.

    La raison doit se lire DANS le fichier, à côté de la marque : sans elle,
    le prochain lecteur la remettra.
    """
    source = _source_lanceur()
    debut = source.index("MARQUE_FUSION")
    voisinage = source[max(0, debut - 1600):debut].lower()
    assert "yaml" in voisinage, (
        "retro-launch.cs ne dit pas, à côté de MARQUE_FUSION, pourquoi elle "
        "n'est pas posée dans un YAML — un lecteur futur la remettrait, et "
        "chaque lancement déposerait une sauvegarde de plus"
    )
    # The guarantee is STRUCTURAL since the two-level YAML merge: a YAML
    # target leaves Fusionner for retro-yaml.cs before the first pose of the
    # marker, and retro-yaml.cs does not know the marker at all. A single
    # pose reached by a YAML target would write a "; " the emulator's reader
    # rejects.
    fusion = source[source.index("static string Fusionner("):]
    delegation = fusion.index("if (yaml) return FusionYaml.Fusionner(")
    assert delegation < fusion.index(".Add(MARQUE_FUSION)"), (
        "retro-launch.cs: a MARQUE_FUSION pose is reachable before YAML "
        "targets are handed to retro-yaml.cs")
    yaml_cs = (launcher.SOURCES / launcher.SOURCE_YAML).read_text(
        encoding="utf-8-sig")
    assert "MARQUE_FUSION" not in yaml_cs, (
        "retro-yaml.cs poses the INI marker, which is not a YAML comment")
    json_cs = (launcher.SOURCES / launcher.SOURCE_JSON).read_text(
        encoding="utf-8-sig")
    assert "MARQUE_FUSION" not in json_cs, (
        "retro-json.cs poses the INI marker; JSON has no comment at all")
    assert fusion.index("if (json) return FusionJson.Fusionner(") < \
        fusion.index(".Add(MARQUE_FUSION)")
    xml_cs = (launcher.SOURCES / launcher.SOURCE_XML).read_text(
        encoding="utf-8-sig")
    assert "MARQUE_FUSION" not in xml_cs, (
        "retro-xml.cs poses the INI marker, which is not an XML comment")
    assert fusion.index("if (xml) return FusionXml.Fusionner(") < \
        fusion.index(".Add(MARQUE_FUSION)")


def test_la_fusion_ne_juge_pas_sa_conformite_sur_ses_propres_marques():
    """Sans cela, la promesse « déjà conforme, rien ne sera réécrit » ne tient
    que tant que personne n'ouvre l'interface de l'émulateur."""
    brutes = [f"ligne {n + 1} : {l.strip()}"
              for n, l in enumerate(_source_lanceur().splitlines())
              if re.search(r"\bfusionne\s*==\s*existant\b", l)]
    assert brutes == [], (
        "la conformité est jugée sur le texte BRUT : une marque effacée par "
        "l'interface de l'émulateur ferait sauvegarder et réécrire le fichier "
        "du propriétaire à chaque lancement — " + " | ".join(brutes)
    )


def test_les_deux_juges_de_conformite_disent_la_meme_chose():
    """Il y en a DEUX : celui qui décide d'écrire, et celui de `--explain`, qui
    est la seule façon de vérifier à distance ce que la fusion ferait. Les
    laisser diverger rendrait « rien ne sera réécrit » à un propriétaire dont
    le fichier est réécrit à chaque clic — un oracle qui ment."""
    source = _source_lanceur()
    juges = re.findall(r"SansMarques\(fusionne\) == SansMarques\(existant\)",
                       source)
    assert len(juges) == 2, (
        "les deux décisions de conformité — l'écriture et --explain — doivent "
        f"passer par le même juge ; {len(juges)} trouvée(s)"
    )


def test_le_juge_de_conformite_retire_la_marque_que_la_fusion_repose():
    """Une seconde constante, ou un littéral recopié, se désaccorderait de
    `MARQUE_FUSION` au premier changement de formulation — et le juge cesserait
    en silence de retirer ce que la fusion pose."""
    source = _source_lanceur()
    corps = source[source.index("static string SansMarques("):]
    corps = corps[:corps.index("\n    }")]
    assert "MARQUE_FUSION" in corps, (
        "SansMarques ne se réfère pas à MARQUE_FUSION : il retirerait autre "
        "chose que ce que la fusion repose"
    )

def test_le_lanceur_ecrit_le_temoin_que_python_va_lire():
    """Le nom du fichier est un CONTRAT entre deux langages, et il n'a pas
    d'autre gardien. Écrit sous un nom, lu sous un autre, il ne produirait
    aucune erreur : `retro status` dirait « le lanceur n'a jamais relevé de
    manette » à chaque lancement, indéfiniment, sur une console qui écrit
    pourtant le fichier à chaque fois."""
    from retro import launcher
    assert launcher.TEMOIN_PADS == "pads.txt"
    assert f'"{launcher.TEMOIN_PADS}"' in _source_lanceur(), (
        "retro-launch.cs n'écrit pas le témoin sous le nom que "
        "launcher.lire_pads va chercher")


def test_le_lanceur_enumere_les_manettes_par_winmm():
    """Le choix retenu par le plan, et il n'est pas esthétique : winmm ne
    demande AUCUNE référence d'assemblage supplémentaire, là où
    System.Management en exigerait une — donc une modification de
    `compiler.cmd`, dont l'encodage cp850 est gardé par un test et dont chaque
    ligne coupée rend le lanceur non compilable sur la console."""
    source = _source_lanceur()
    for symbole in ("winmm.dll", "joyGetNumDevs", "joyGetDevCapsW",
                    "wMid", "wPid", "szPname"):
        assert symbole in source, (
            f"retro-launch.cs n'utilise plus « {symbole} » : l'énumération "
            "des manettes a changé de moyen, et ce changement doit être "
            "réexaminé au regard de compiler.cmd")
    # Le contrôle porte sur l'USAGE, pas sur la mention : la source EXPLIQUE
    # en commentaire pourquoi elle n'emprunte pas cette voie, et interdire le
    # mot effacerait justement l'explication. Ce qu'on refuse est la directive
    # « using », seule forme qui obligerait à ajouter une référence.
    usings = [l.strip() for l in source.splitlines()
              if l.strip().startswith("using ")]
    assert not [u for u in usings if "System.Management" in u], (
        "le lanceur importe System.Management : cela exigerait une référence "
        "d'assemblage, donc une modification de compiler.cmd — dont chaque "
        "ligne coupée rend le lanceur non compilable sur la console. C'est "
        "très exactement ce que le recours à winmm existe pour éviter.")


def test_le_temoin_des_manettes_porte_la_date_en_culture_invariante():
    """LE MÊME CONTRAT QUE bootstrap.txt, ET POUR LA MÊME RAISON. Dans un
    format personnalisé, « : » est le séparateur d'heure DE LA CULTURE et
    l'année suit son calendrier : une culture exotique sur la console
    écrirait une date que `lire_pads` ne reconnaîtrait pas — et le rapport
    dirait « jamais relevé de manette » sans qu'un mot soit dit."""
    source = _source_lanceur()
    bloc = source[source.index("InscrireTemoinPads"):]
    assert '"yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture' in bloc, (
        "le témoin des manettes n'écrit pas sa date en culture invariante")


def test_ecrire_le_temoin_des_manettes_ne_peut_pas_empecher_un_jeu(tmp_path):
    """La règle du lanceur, et `InscrireTemoin` en est le modèle exact : rien
    de ce qui SERT À OBSERVER ne doit pouvoir priver le propriétaire de son
    jeu. Une manette illisible, un partage verrouillé, un pilote absent —
    aucun de ces cas n'a de rapport avec le fait de lancer une ROM.

    Le contrôle porte sur la STRUCTURE : la méthode entière doit être sous
    try/catch, et le catch doit noter plutôt que se taire — un échec muet
    ferait croire à zéro manette sur une console qui en a une.
    """
    source = _source_lanceur()
    debut = source.index("static void InscrireTemoinPads")
    corps = source[debut:source.index("\n    static ", debut + 10)]
    assert "try" in corps and "catch (Exception" in corps, (
        "InscrireTemoinPads n'est pas protégée : une exception y remonterait "
        "à Main(), qui affiche une boîte MODALE — et une console de salon "
        "pilotée à la manette n'a personne pour cliquer. Le jeu ne "
        "démarrerait jamais.")
    assert "Noter(" in corps, (
        "l'échec est avalé sans un mot : un témoin non écrit se lirait comme "
        "« aucune manette », qui est un constat, et non comme « on n'a pas "
        "pu regarder », qui n'en est pas un")


def test_le_lanceur_note_le_nombre_de_manettes_a_chaque_lancement():
    """Le journal est la seule trace qui reste quand le témoin ne s'écrit
    pas. Sans elle, un témoin absent ne se distingue pas d'un lanceur qui
    n'a jamais essayé."""
    source = _source_lanceur()
    debut = source.index("static void InscrireTemoinPads")
    corps = source[debut:source.index("\n    static ", debut + 10)]
    assert "manette" in corps.lower(), (
        "rien n'est noté au journal sur les manettes vues")


def test_le_temoin_des_manettes_est_ecrit_avant_le_demarrage_de_l_emulateur():
    """« L'énumération des manettes AVANT de démarrer l'émulateur » : une fois
    le processus lancé, le lanceur peut être en train de rendre la main, et
    le témoin décrirait alors une session déjà finie."""
    source = _source_lanceur()
    appel = source.index("InscrireTemoinPads(")
    # Le second appel — la définition étant la première occurrence du nom.
    appels = [n for n in range(len(source))
              if source.startswith("InscrireTemoinPads(", n)]
    assert len(appels) >= 2, "InscrireTemoinPads est définie mais jamais appelée"
    demarrage = source.index("new ProcessStartInfo(")
    assert min(appels) < demarrage and appel < demarrage


def test_le_lanceur_refuse_une_extension_de_cible_inconnue():
    """Avant ce refus, la fusion traitait en INI TOUT ce qui n'etait pas YAML.

    Une cible d'un troisieme format y aurait ete fusionnee sans que personne
    ne l'ait decide, et si le fichier n'en etait pas un, `CleDe` n'aurait
    trouve aucun « = » : aucune cle posee, aucun message, le reglage jamais
    impose. C'est exactement le defaut que la fusion YAML a deja coute une
    fois — et la meme mesure y avait repondu, en NOMMANT les dialectes.

    Ce test lit la SOURCE, faute de compilateur C# sur cette machine.
    """
    source = _source_lanceur()
    assert "EstIni(" in source, (
        "le lanceur n'enumere pas les extensions qu'il fusionne en INI : il "
        "les suppose, ce qui revient a fusionner en silence un format qu'il "
        "n'a jamais examine"
    )
    assert "!yaml && !json && !xml && !EstIni(cible)" in source, (
        "EstIni existe mais rien ne s'en sert : une extension inconnue "
        "resterait fusionnee en INI, sans un mot"
    )


def test_les_deux_cotes_connaissent_les_memes_dialectes():
    """Le lanceur et le paquet doivent s'accorder : une extension acceptee a
    l'ecriture du profil et refusee au lancement ferait echouer le
    proprietaire devant sa television, pour un profil que l'hote avait
    valide."""
    source = _source_lanceur()
    for ext in profiles._INI + profiles._YAML:
        assert f'"{ext}"' in source, (
            f"{ext} est un dialecte connu du paquet mais absent du lanceur : "
            "un profil qui l'emploie se chargerait ici et echouerait la-bas"
        )


def test_the_launcher_merges_as_ini_exactly_the_package_ini_extensions():
    """The other direction of the mirror: an extension the launcher still
    merged as INI while the package refuses it would come back the day a
    profile check is loosened. Read from the source, as above."""
    source = _source_lanceur()
    corps = source[source.index("static bool EstIni("):]
    corps = corps[:corps.index("}")]
    assert sorted(re.findall(r'ext == "(\.[a-z0-9]+)"', corps)) == sorted(
        profiles._INI)


def test_aucun_profil_ne_nie_l_amorcage_qu_il_porte():
    """L'EN-TETE EST CRU. Un profil qui declare « pas de bloc [[bootstrap]] »
    en portant un bloc ment a son lecteur — et cette phrase-la, ecrite pour
    dire « personne n'a encore regarde », devient une invitation a ne pas
    regarder un fichier qui, lui, impose des cles.

    Mesure le 2026-08-30 : l'en-tete de pcsx2.toml disait exactement cela
    apres qu'un bloc y eut ete ajoute, et la garde de l'amorcage ne l'a pas
    vu — elle exigeait qu'un profil DISE ou il en est, pas que ce qu'il dise
    soit vrai.
    """
    menteurs = []
    for f in sorted(PROFILS.glob("*.toml")):
        texte = f.read_text(encoding="utf-8")
        profil = profiles.load_profile(f)
        if profil.bootstraps and "pas de bloc [[bootstrap]]" in texte:
            menteurs.append(f.name)
    assert menteurs == [], (
        "ces profils portent un [[bootstrap]] et affirment pourtant le "
        f"contraire dans leur en-tete : {menteurs}"
    )


def _valeurs_ini(fragment: str) -> list[tuple[str, str, str]]:
    """Les triplets (section, clé, valeur) d'un fragment INI, dans l'ordre."""
    section, sortie = "", []
    for ligne in fragment.splitlines():
        nu = ligne.strip()
        if not nu or nu[0] in ";#":
            continue
        if nu.startswith("[") and nu.endswith("]"):
            section = nu[1:-1].strip()
        elif "=" in nu:
            cle, valeur = nu.split("=", 1)
            sortie.append((section, cle.strip(), valeur.strip()))
    return sortie


def test_dolphin_impose_quatre_ports_par_index_xinput():
    """Les quatre manettes, et le SEUL identifiant qui survive à un mélange.

    Dolphin compare un périphérique par le triplet (source, index, NOM) —
    `DeviceQualifier`. Le nom en fait partie, et l'index se compte PAR NOM
    (`ControllerInterface::AddDevice`) : deux types de manettes mélangés
    donnent DEUX périphériques d'index 0, et aucun ordre de ports n'est
    exprimable. C'est pour ça que ces deux fichiers étaient réputés
    impossibles à livrer.

    « XInput/N/Gamepad » ne tient que parce qu'Apollo épingle désormais
    « gamepad = x360 » : quatre manettes Xbox 360 identiques, et
    `Device::GetPreferredId()` (XInput.cpp, révision 2606a) rend l'index
    utilisateur XInput — le port 1 EST la manette XInput 0, pas la première
    énumérée. Le jour où quelqu'un remet Apollo en « auto », ces quatre
    lignes cessent d'être vraies en silence : c'est ce couplage-là que ce
    test rend visible.
    """
    profil = profiles.load_profile(PROFILS / "dolphin.toml")
    attendu = {
        "GCPadNew.ini": [f"GCPad{n + 1}" for n in range(4)],
        "WiimoteNew.ini": [f"Wiimote{n + 1}" for n in range(4)],
    }
    # LA TROISIÈME CIBLE, ajoutée le 2026-08-30 : Dolphin.ini ne porte aucune
    # manette — c'est le fichier de réglages général, et « retro » n'y touche
    # que la langue. Elle est nommée ICI plutôt que laissée passer, pour que
    # la garde ci-dessous continue de refuser une cible que personne n'a
    # voulue : c'est elle qui a signalé cet ajout, et elle doit pouvoir
    # signaler le suivant.
    SANS_MANETTE = {"Dolphin.ini"}
    vus = {}
    for b in profil.bootstraps:
        nom = b.target.rsplit("\\", 1)[-1]
        assert nom in attendu or nom in SANS_MANETTE, (
            f"cible d'amorçage inattendue : {b.target}")
        if nom in SANS_MANETTE:
            assert not b.enforced.strip(), (
                f"dolphin.toml : {nom} impose des clés hors du régime des "
                "langues. Si c'est voulu, ce test doit le dire ; sinon, c'est "
                "un réglage qui échappe au propriétaire sans être documenté.")
            continue
        triplets = _valeurs_ini(b.enforced)
        sections = [s for s, _, _ in triplets]
        # dict.fromkeys : les sections DANS L'ORDRE, sans doublon.
        assert list(dict.fromkeys(sections)) == attendu[nom], (
            f"dolphin.toml : {nom} n'impose plus les quatre ports "
            f"{attendu[nom]} — reçu {list(dict.fromkeys(sections))}. Un port "
            "retiré n'est pas une manette qui répond mal : c'est un joueur "
            "qui ne peut pas se brancher, et rien ne le dit.")
        appareils = [(s, v) for s, c, v in triplets if c == "Device"]
        assert appareils == [(sec, f"XInput/{n}/Gamepad")
                             for n, sec in enumerate(attendu[nom])], (
            f"dolphin.toml : les périphériques de {nom} ne sont plus les "
            f"quatre index XInput — reçu {appareils}. Tout autre identifiant "
            "nomme un TYPE de manette, et une liaison qui ne correspond à "
            "aucun périphérique est ignorée en silence.")
        vus[nom] = True
    assert sorted(vus) == sorted(attendu), (
        f"dolphin.toml ne vise plus les deux fichiers de manette : {sorted(vus)}")


def test_dolphin_ouvre_les_quatre_prises_gamecube():
    """Les quatre [GCPad] ne servent à RIEN sans ces trois options.

    Une prise GameCube que Dolphin ne déclare pas occupée ne lit aucune
    manette, quelle que soit la configuration d'entrée : le défaut de
    SIDevice1 à SIDevice3 est SIDEVICE_NONE (MainSettings.cpp, révision
    2606a), et 6 est SIDEVICE_GC_CONTROLLER (SI_Device.h, même révision). Les
    trois joueurs supplémentaires seraient parfaitement configurés et
    parfaitement muets — la panne exacte que ce dépôt refuse partout.
    """
    profil = profiles.load_profile(PROFILS / "dolphin.toml")
    for s in profil.systems:
        for n in (1, 2, 3):
            assert f"Dolphin.Core.SIDevice{n}=6" in s.launch, (
                f"dolphin.toml [{s.id}] : la prise {n + 1} n'est plus "
                f"ouverte — {s.launch}")


def test_pcsx2_impose_les_deux_prises_de_la_playstation_2():
    """Deux ports, et deux seulement : c'est le matériel, pas un travail
    inachevé. Au-delà il faut un multitap, que [Pad] MultitapPort1 activerait
    pour TOUS les jeux en renumérotant les emplacements — un jeu qui ne le
    gère pas verrait alors un périphérique inconnu là où il attend une
    manette.

    Le second port se distingue du premier par le SEUL index de joueur SDL
    (`SDL-1`), jamais par un nom de périphérique : `ConvertKeyToString`
    (pcsx2/Input/SDLInputSource.cpp v2.6.3) formate « SDL-{} » à partir de
    `player_id`.
    """
    b, = profiles.load_profile(PROFILS / "pcsx2.toml").bootstraps
    triplets = _valeurs_ini(b.enforced)
    for port, index in (("Pad1", "SDL-0/"), ("Pad2", "SDL-1/")):
        liaisons = [(c, v) for s, c, v in triplets
                    if s == port and c != "Type"]
        assert len(liaisons) == 26, (
            f"pcsx2.toml : [{port}] porte {len(liaisons)} liaisons et non 26. "
            "En retirer une rend un bouton muet sans qu'aucun message ne le "
            "dise.")
        hors = [f"{c} = {v}" for c, v in liaisons if not v.startswith(index)]
        assert hors == [], (
            f"pcsx2.toml : [{port}] ne s'adresse plus au joueur SDL "
            f"« {index[:-1]} » : " + " | ".join(hors))
    types = [(s, v) for s, c, v in triplets if c == "Type"]
    assert types == [("Pad1", "DualShock2"), ("Pad2", "DualShock2")], (
        f"pcsx2.toml : les types de manette ont changé — {types}. Un port "
        "sans Type reste « None » : il est configuré et débranché.")


def test_les_deux_documents_qui_INVOQUENT_la_garde_des_deux_fragments():
    """DEUX DOCUMENTS AFFIRMENT QU'UNE GARDE EXISTE, et elle n'existait pas.

    `retro-launch.cs` écrit « les deux fragments ne partagent aucune cle, une
    garde du profil le refuse » et s'autorise, sur cette foi, à fixer l'ordre
    de fusion par pure lisibilité ; la conception écrit « L'ordre est sans
    effet sur le résultat — ils ne partagent aucune clé ». Un profil dont
    `enforced` et la table de langues posaient la MÊME clé se chargeait
    pourtant sans un mot, et l'ordre de fusion tranchait en silence.

    La garde a été ajoutée plutôt que les phrases retirées : deux documents
    qui mentent sur un garde-fou sont pires que son absence. Ce test tient les
    trois ensemble — si la garde disparaît, ce sont les deux affirmations qui
    doivent partir avec elle, et non l'inverse.
    """
    from retro import profiles as profiles_mod
    source = _source_lanceur()
    assert ("les deux fragments ne partagent aucune cle, une\n        // garde "
            "du profil le refuse") in source, (
        "la source du lanceur n'invoque plus cette garde : ce test et la "
        "garde elle-même sont à réexaminer ensemble")
    spec = (pathlib.Path(__file__).resolve().parents[1] / "docs"
            / "superpowers" / "specs" / "2026-08-30-langue-design.md"
            ).read_text(encoding="utf-8")
    assert "ne partagent aucune clé" in spec
    assert hasattr(profiles_mod, "_valider_impose_contre_langues"), (
        "la garde que ces deux documents invoquent n'existe pas : ils "
        "mentent tous les deux sur un garde-fou, et l'ordre de fusion "
        "décide seul du réglage")


# --- LA GARDE DE D12 : chaque cible dit OÙ EN EST SA LANGUE ----------------
#
# Le modèle exact de la garde de vibration, et pour la raison inverse de celle
# qui la rendait inutile hier : tant qu'AUCUNE entrée ne portait de table, la
# réponse était « aucune, partout » et les deux silences se valaient. Les
# premières tables relevées arment le piège que D12 annonce — une entrée sans
# table devient indiscernable d'une entrée dont l'absence de langue a été
# MESURÉE, et le rapport dit des deux la même phrase.
#
# LE DÉSARMEMENT EST STRUCTUREL, jamais nominatif : une entrée sort de cette
# garde en déclarant une table OU en déclarant `langue_absente` avec sa
# raison. Il n'existe aucune liste d'exemptions — c'est très exactement ce que
# D10 reproche aux gardes qui en portent une.
def test_chaque_cible_d_amorcage_dit_ou_en_est_sa_langue():
    """Une cible qui ne déclare ni table ni aveu est un relevé qui reste dû,
    et rien ne le dit : à l'écran, « cet émulateur n'a pas de réglage de
    langue » et « personne n'a regardé » se lisent tous les deux comme un jeu
    en anglais.

    Ce test tombe le jour où quelqu'un ajoute un `[[bootstrap]]` sans se
    poser la question de sa langue — c'est son seul objet.
    """
    muettes = []
    for f in sorted(PROFILS.glob("*.toml")):
        profil = profiles.load_profile(f)
        for rang, amorcage in enumerate(profil.bootstraps, 1):
            if amorcage.langues or amorcage.langue_absente:
                continue
            muettes.append(f"{f.name} [[bootstrap]] n°{rang} → "
                           f"{amorcage.target}")
    assert not muettes, (
        "ces cibles d'amorçage ne disent pas où en est leur langue (dette "
        "D12) — il leur manque SOIT une table « [bootstrap.langue] », SOIT "
        "un « langue_absente » qui dise ce qui a été constaté et où :\n  "
        + "\n  ".join(muettes))


# --- D2 : le remplissage de Flycast, gelé contre sa source ----------------
#
# Flycast est le SEUL des sept émulateurs sans bloc de rendu qui puisse en
# recevoir un sans rien inventer : son « -config section:clé=valeur » pose
# n'importe quelle clé de façon TRANSITOIRE, sans réécrire l'emu.cfg du
# propriétaire (core/cfg/cl.cpp et core/cfg/ini.cpp, révision v2.7). Les six
# autres n'ont aucun moyen de recevoir un réglage de rendu en ligne de
# commande — voir docs/dettes.md, D2.
#
# Cette garde gèle les quatre valeurs qui décident de l'image, parce que
# chacune est un piège documenté :
#   · la SECTION est le mot « config », et le drapeau s'appelle aussi
#     « -config » : « -config config:… » a l'air d'une faute de frappe et
#     c'est la forme juste. « -config rend:… » crée une section morte ;
#   · rend.IntegerScale porte le S majuscule de WideScreen, quand ses voisins
#     WidescreenGameHacks et ScreenStretching l'ont minuscule ;
#   · rend.LinearInterpolation a pour défaut TRUE : ne pas l'éteindre laisse
#     un filtre linéaire par-dessus la mise à l'échelle entière, donc une
#     image floue qu'on croirait normale — la faute exacte de D2 ;
#   · rend.Resolution est une HAUTEUR EN PIXELS, pas un multiplicateur
#     (core/rend/transform_matrix.cpp : `RenderResolution / 480.f`).
def test_flycast_pose_son_remplissage_par_la_ligne_de_commande():
    """Les valeurs viennent de la révision v2.7 épinglée au manifeste, et
    aucune n'est le défaut de Flycast — un essai dont la valeur posée est le
    défaut ne peut rien conclure, c'est le troisième faux oracle de D2."""
    profil = profiles.load_profile(PROFILS / "flycast.toml")
    systeme = profil.systems[0]
    assert systeme.render is not None, (
        "flycast.toml n'a plus de bloc de rendu : les trois modes lanceraient "
        "la même commande, et « retro status » le nommerait sans le corriger")
    natif, plein = systeme.render.native, systeme.render.full
    # NATIF : la trame d'origine, agrandie d'un multiple entier, sans filtre.
    assert "rend.Resolution=480" in natif.args
    assert "rend.IntegerScale=yes" in natif.args
    assert "rend.LinearInterpolation=no" in natif.args
    assert natif.fill == "entier"
    # PLEIN : la résolution interne montée à la session, mise à l'échelle
    # ajustée. {height} et non {scale} — la clé attend des PIXELS.
    assert "rend.Resolution={height}" in plein.args
    assert "rend.IntegerScale=no" in plein.args
    assert plein.fill == "ajuste"
    # LA SECTION, sur les deux modes : « config », le piège de ce profil.
    for mode in (natif, plein):
        assert "-config config:" in mode.args, (
            "la section des clés de rendu de Flycast est le mot « config » "
            "(core/cfg/option.h : le paramètre `section` vaut \"config\" par "
            "défaut). « -config rend:… » créerait une section que Flycast ne "
            "lit jamais, sans un mot.")


# --- D12 : « --explain » n'a plus le droit de répondre « non » à tort ------
#
# Le mensonge que D12 annonçait comme futur est NÉ le 2026-08-30 :
# `dolphin.toml` déclare une table de langues sur `Dolphin.ini` et AUCUNE clé
# `enforced` — `test_dolphin_impose_les_quatre_ports` l'exige même
# explicitement. Le plan écrit donc `bootstrap_enforced.<n>` vide, et
# `amorcage_a_poser.<n>` ne consultait que cette ligne : il répondait
# « non (la cible existe) » sur une cible où une fusion de langue aura bel et
# bien lieu au prochain jeu.
#
# UN CONTRÔLE QUI RÉPOND « NON » À TORT EST PIRE QUE PAS DE CONTRÔLE, parce
# qu'on s'en sert : c'est le seul état de l'amorçage vérifiable à distance,
# sans lancer de jeu.
#
# La correction est en C#, et **il n'existe aucun compilateur C# sur l'hôte** :
# le lanceur ne peut donc pas se mettre à SIMULER la fusion de langue ici sans
# être vu tourner. Il avoue son ignorance à la place — un aveu est
# exploitable, un faux négatif ne l'est pas.
def test_explain_avoue_son_ignorance_sur_une_cible_qui_n_a_que_des_langues():
    """Sans cette garde, le seul contrôle à distance de l'amorçage ment sur
    une cible LIVRÉE, et rien ne le dit."""
    from retro import launcher
    source = (launcher.SOURCES / launcher.SOURCE).read_text(
        encoding="utf-8-sig")
    # La clé que le plan écrit dès qu'une entrée porte une table : c'est elle
    # qui distingue « rien à poser » de « une fusion de langue aura lieu ».
    assert '"bootstrap_langue."' in source, (
        "le lanceur ne compose plus le préfixe des lignes de langue")
    debut = source.index("amorcage_a_poser.")
    # La branche « la cible existe » doit consulter la langue AVANT de
    # conclure. On lit la fenêtre qui précède l'écriture de la ligne.
    fenetre = source[max(0, debut - 3000):debut]
    assert "non (la cible existe)" in fenetre, (
        "la branche « la cible existe » a disparu : ce test ne garde plus rien")
    assert 'Indice("bootstrap_langue.", n)' in fenetre, (
        "« amorcage_a_poser » ne consulte toujours que "
        "« bootstrap_enforced » : sur une entrée qui ne porte QU'une table de "
        "langues — dolphin.toml, Dolphin.ini — il répond « non (la cible "
        "existe) » alors que la fusion de langue aura lieu au prochain jeu. "
        "Un contrôle qui répond « non » à tort est pire que pas de contrôle.")
    assert "inconnu (" in fenetre, (
        "le lanceur doit AVOUER son ignorance plutôt que répondre « non » : "
        "il ne sait pas simuler la fusion de langue, et un aveu est "
        "exploitable quand un faux négatif ne l'est pas")


# --- L'ARBITRAGE DE L'EN-TÊTE EFFACÉ REPOSE SUR CE FAIT-CI ----------------
#
# Rendu le 2026-09-04 : on ACCEPTE qu'un `settings.ini` de la console puisse
# perdre son en-tête explicatif après un passage par l'interface de
# DuckStation, plutôt que d'étendre la fusion — qui ne connaît que des couples
# section/clé — à du texte libre.
#
# Ce qui a tranché n'est pas un goût, c'est une mesure : DuckStation efface
# les commentaires à une fermeture propre DEPUIS SON INTERFACE, et sous
# « -batch -nogui » — le seul mode que la console emploie — la réécriture
# n'a pas lieu. La perte exige donc un geste humain délibéré, accompli par la
# personne même à qui l'en-tête s'adresse, au moment où elle a l'interface
# sous les yeux.
#
# TOUT L'ARBITRAGE REPOSE SUR CE « SEUL MODE ». Le jour où un profil lancerait
# DuckStation avec son interface, l'en-tête deviendrait effaçable par le
# fonctionnement NORMAL de la console — et l'arbitrage serait faux EN SILENCE,
# sans que personne ne relise cette section-là. Ce qui doit tenir s'épingle ;
# ce qui n'est qu'observé finit par bouger.
def test_duckstation_ne_se_lance_jamais_avec_son_interface():
    """Si ce test tombe, l'arbitrage de l'en-tête effacé est à REPRENDRE —
    pas la ligne de lancement à rendre verte."""
    profil = profiles.load_profile(PROFILS / "duckstation.toml")
    for systeme in profil.systems:
        lance = systeme.launch
        assert "-nogui" in lance, (
            f"duckstation.toml [{systeme.id}] : « -nogui » a disparu de la "
            "ligne de lancement. L'arbitrage de l'en-tête effacé (D2) repose "
            "sur le fait que la console n'ouvre JAMAIS l'interface de "
            "DuckStation : c'est elle, et elle seule, qui réécrit le "
            "settings.ini en effaçant tous ses commentaires. Reprendre "
            "l'arbitrage avant de changer cette ligne.")
        assert "-batch" in lance, (
            f"duckstation.toml [{systeme.id}] : « -batch » a disparu. Même "
            "raison que « -nogui » ci-dessus — et sans lui, éteindre le jeu "
            "rend la fenêtre de bibliothèque de DuckStation au lieu de rendre "
            "la main à Steam.")


def test_l_en_tete_de_duckstation_dit_qu_il_est_effacable():
    """La seconde contrepartie de l'arbitrage. Un en-tête qui explique trois
    catégories de réglages mais tait sa PROPRE fragilité est incomplet : le
    propriétaire qui le relit après un passage par l'interface ne trouve
    rien, et rien ne lui dit que quelque chose a été perdu.

    Les clés, elles, sont reposées — c'est le rôle d'`enforced`. C'est
    l'explication qui ne revient pas, et c'est exactement ce qu'il faut
    dire."""
    profil = profiles.load_profile(PROFILS / "duckstation.toml")
    entete = profil.bootstraps[0].content.lower()
    assert "efface" in entete or "effacé" in entete or "efface" in entete, (
        "l'en-tête de duckstation.toml ne dit pas qu'il peut être effacé. "
        "L'arbitrage de D2 ne tient qu'avec cet aveu.")
    assert "commentaire" in entete, (
        "l'en-tête ne dit pas CE QUI est effacé — les commentaires, dont "
        "lui-même — ni que les clés, elles, sont reposées")
