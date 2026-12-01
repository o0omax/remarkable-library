"""Builds a demo library of public-domain classics in the format of the reMarkable desktop cache.

Lets you try the app without a reMarkable, and is used for the README screenshots.
The PDFs only contain a cover and a short description written for this demo, not the books.

    python demo/make_demo_library.py            # -> demo/cache/
    set RM_REMARKABLE_CACHE=demo/cache  &  set RM_DATA_DIR=demo/data
    python build_index.py && python cluster.py && python app.py
"""
import json
import os
import sys
import time
import uuid

import pymupdf

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "cache")
NS = uuid.UUID("6f1c3a52-7d1e-4a55-9a51-0c3b5d1e2f10")  # stable ids across runs

COLORS = {
    "Fiction": (0.16, 0.27, 0.42),
    "Adventure & Fantastic": (0.47, 0.20, 0.18),
    "Philosophy": (0.20, 0.36, 0.30),
    "Science & History": (0.45, 0.37, 0.18),
    "Poetry": (0.38, 0.24, 0.42),
    "Articles": (0.30, 0.30, 0.32),
}

# (folder, title, author, description)
BOOKS = [
    ("Fiction", "Pride and Prejudice", "Jane Austen",
     "A novel of manners. Elizabeth Bennet and the proud Mr Darcy misjudge each other until pride and prejudice "
     "give way to love. A comedy about marriage, money and class in rural England."),
    ("Fiction", "Emma", "Jane Austen",
     "Emma Woodhouse, clever and rich, plays matchmaker in her village and learns how little she understands "
     "of her own heart. Courtship, social rank and self-knowledge."),
    ("Fiction", "Jane Eyre", "Charlotte Bronte",
     "An orphaned governess falls in love with her brooding employer, Mr Rochester, and discovers the secret "
     "of Thornfield Hall. A story of independence, love and conscience."),
    ("Fiction", "Wuthering Heights", "Emily Bronte",
     "On the Yorkshire moors the passionate, destructive love between Catherine and Heathcliff poisons two "
     "families across generations. Revenge, obsession and the wild landscape."),
    ("Fiction", "Middlemarch", "George Eliot",
     "A study of provincial life: the idealistic Dorothea Brooke and the young doctor Lydgate struggle with "
     "marriage, ambition and reform in an English town."),
    ("Fiction", "Great Expectations", "Charles Dickens",
     "The orphan Pip receives a fortune from an unknown benefactor and must learn what makes a gentleman. "
     "Guilt, ambition, class and loyalty in Victorian London."),
    ("Fiction", "A Tale of Two Cities", "Charles Dickens",
     "London and Paris before and during the French Revolution. Sacrifice and resurrection amid the terror "
     "of the guillotine."),
    ("Fiction", "Anna Karenina", "Leo Tolstoy",
     "Anna's affair with Count Vronsky destroys her place in Russian society, while Levin searches for "
     "meaning in faith, family and work on the land. Love, marriage and guilt."),
    ("Fiction", "Crime and Punishment", "Fyodor Dostoevsky",
     "The student Raskolnikov murders a pawnbroker to prove he is extraordinary, and is consumed by guilt. "
     "A psychological novel about conscience, suffering and redemption."),
    ("Fiction", "The Brothers Karamazov", "Fyodor Dostoevsky",
     "Three brothers and the murder of their father. Faith and doubt, freedom and moral responsibility, "
     "and the question whether everything is permitted if there is no God."),
    ("Fiction", "Madame Bovary", "Gustave Flaubert",
     "Emma Bovary, bored with her marriage to a country doctor, seeks romance in affairs and debt. "
     "Realism about illusion, desire and provincial life."),
    ("Fiction", "Die Verwandlung", "Franz Kafka",
     "Gregor Samsa erwacht eines Morgens als riesiges Ungeziefer. Eine Erzaehlung ueber Entfremdung, "
     "Familie und Arbeit."),
    ("Fiction", "Der Process", "Franz Kafka",
     "Josef K. wird eines Morgens verhaftet, ohne zu wissen warum, und verstrickt sich in ein "
     "undurchschaubares Gericht. Ein Roman ueber Schuld, Buerokratie und Ohnmacht."),
    ("Adventure & Fantastic", "Moby-Dick", "Herman Melville",
     "Captain Ahab hunts the white whale that took his leg. A sea voyage on the whaler Pequod, obsession, "
     "fate and the sea."),
    ("Adventure & Fantastic", "Treasure Island", "Robert Louis Stevenson",
     "Young Jim Hawkins sails in search of buried pirate treasure and meets the cunning one-legged Long John "
     "Silver. Pirates, maps and mutiny."),
    ("Adventure & Fantastic", "The Time Machine", "H. G. Wells",
     "A Victorian inventor travels to the year 802,701 and finds humanity split into the Eloi and the Morlocks. "
     "Science fiction about evolution and class."),
    ("Adventure & Fantastic", "The War of the Worlds", "H. G. Wells",
     "Martians land in England and lay waste to the country with heat rays and fighting machines. "
     "An early science fiction invasion story."),
    ("Adventure & Fantastic", "Twenty Thousand Leagues Under the Seas", "Jules Verne",
     "Professor Aronnax is held aboard Captain Nemo's submarine Nautilus on a voyage through the oceans. "
     "Adventure, technology and the sea."),
    ("Adventure & Fantastic", "Frankenstein", "Mary Shelley",
     "Victor Frankenstein creates a living being and abandons it. The creature's loneliness turns to revenge. "
     "Gothic horror and science fiction about creation and responsibility."),
    ("Adventure & Fantastic", "Dracula", "Bram Stoker",
     "Told in letters and diaries: Count Dracula travels from Transylvania to England, and a small group "
     "hunts the vampire. Gothic horror."),
    ("Adventure & Fantastic", "Strange Case of Dr Jekyll and Mr Hyde", "Robert Louis Stevenson",
     "A respected doctor turns himself into the evil Mr Hyde. Gothic horror about the double nature of man."),
    ("Philosophy", "Meditations", "Marcus Aurelius",
     "The private notes of a Roman emperor: Stoic reflections on duty, death, the shortness of life and "
     "accepting what we cannot control."),
    ("Philosophy", "On the Shortness of Life", "Seneca",
     "Life is not short, we waste much of it. Seneca's Stoic essay on time, busyness, leisure and living "
     "wisely now instead of postponing life."),
    ("Philosophy", "The Republic", "Plato",
     "Socrates asks what justice is and imagines the ideal city ruled by philosopher kings. With the "
     "allegory of the cave and the theory of forms."),
    ("Philosophy", "Nicomachean Ethics", "Aristotle",
     "What is the good life? Aristotle on happiness (eudaimonia), virtue as the mean between extremes, "
     "friendship and practical wisdom."),
    ("Philosophy", "Beyond Good and Evil", "Friedrich Nietzsche",
     "A critique of past philosophers and of conventional morality. The will to power, master and slave "
     "morality, and the philosopher of the future."),
    ("Philosophy", "Also sprach Zarathustra", "Friedrich Nietzsche",
     "Zarathustra steigt vom Berg herab und lehrt den Uebermenschen, den Tod Gottes und die ewige Wiederkunft. "
     "Ein philosophisches Gedicht in Prosa."),
    ("Philosophy", "Discourse on the Method", "Rene Descartes",
     "Descartes doubts everything that can be doubted and arrives at 'I think, therefore I am'. Rules for "
     "reasoning and the foundations of modern philosophy and science."),
    ("Philosophy", "Walden", "Henry David Thoreau",
     "Two years in a cabin by Walden Pond: simple living, self-reliance, nature and the question of what "
     "we really need."),
    ("Philosophy", "Essays", "Michel de Montaigne",
     "Montaigne tries out his judgement on everything: friendship, death, education, cannibals and himself. "
     "The invention of the personal essay."),
    ("Philosophy", "On Liberty", "John Stuart Mill",
     "The limits of the power society may exercise over the individual: freedom of thought and speech, "
     "the harm principle and individuality."),
    ("Science & History", "On the Origin of Species", "Charles Darwin",
     "The theory of evolution by natural selection: variation, the struggle for existence, and the descent "
     "of all species from common ancestors."),
    ("Science & History", "The Voyage of the Beagle", "Charles Darwin",
     "Darwin's journal of his voyage around the world: geology, animals and plants of South America and "
     "the Galapagos islands."),
    ("Science & History", "Relativity: The Special and General Theory", "Albert Einstein",
     "Einstein explains relativity for the general reader: simultaneity, space and time, the speed of light, "
     "gravitation and curved space-time."),
    ("Science & History", "The Wealth of Nations", "Adam Smith",
     "The division of labour, markets, prices, trade and the invisible hand. The founding work of "
     "economics and free-market thought."),
    ("Science & History", "The Prince", "Niccolo Machiavelli",
     "How a ruler gains and keeps power: virtue and fortune, whether it is better to be loved or feared. "
     "Political realism in Renaissance Italy."),
    ("Science & History", "The Art of War", "Sun Tzu",
     "Ancient Chinese treatise on strategy: know yourself and your enemy, win without fighting, deception, "
     "terrain and leadership."),
    ("Science & History", "The Decline and Fall of the Roman Empire", "Edward Gibbon",
     "The history of the Roman Empire from its height to the fall of Constantinople: emperors, barbarians, "
     "Christianity and decay."),
    ("Science & History", "Common Sense", "Thomas Paine",
     "A pamphlet of 1776 arguing for American independence from Britain and against hereditary monarchy."),
    ("Poetry", "Leaves of Grass", "Walt Whitman",
     "Free verse poems celebrating the self, the body, democracy and America. With 'Song of Myself'."),
    ("Poetry", "Poems", "Emily Dickinson",
     "Short lyric poems on death, immortality, nature and the inner life, with dashes and slant rhyme."),
    ("Poetry", "Songs of Innocence and of Experience", "William Blake",
     "Poems showing the two contrary states of the human soul: the lamb and the tyger, childhood and "
     "corruption."),
    ("Poetry", "The Divine Comedy", "Dante Alighieri",
     "Dante's journey through Hell, Purgatory and Paradise, guided by Virgil and Beatrice. An epic poem "
     "about sin, redemption and divine love."),
    ("Poetry", "Faust", "Johann Wolfgang von Goethe",
     "Der Gelehrte Faust schliesst einen Pakt mit Mephisto. Eine Tragoedie in Versen ueber Erkenntnis, "
     "Verfuehrung und Schuld."),
    ("Articles", "Self-Reliance", "Ralph Waldo Emerson",
     "Essay: trust yourself, avoid conformity and follow your own instincts and ideas."),
    ("Articles", "Civil Disobedience", "Henry David Thoreau",
     "Essay: individuals should not let governments override their conscience, and should refuse to "
     "cooperate with injustice."),
    ("Articles", "The Gospel of Wealth", "Andrew Carnegie",
     "Essay of 1889: the responsibility of the rich to use their fortunes for the public good."),
]


def uid(name):
    return str(uuid.uuid5(NS, name))


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def make_pdf(path, folder, title, author, text):
    doc = pymupdf.open()
    w, h = 420, 595
    color = COLORS[folder]
    cover = doc.new_page(width=w, height=h)
    cover.draw_rect(cover.rect, color=None, fill=color)
    cover.draw_rect(pymupdf.Rect(24, 24, w - 24, h - 24), color=(1, 1, 1), width=0.8)
    cover.insert_textbox(pymupdf.Rect(48, 170, w - 48, 360), title, fontname="tiro", fontsize=30,
                         color=(1, 1, 1), align=pymupdf.TEXT_ALIGN_CENTER)
    cover.draw_line((w / 2 - 40, 380), (w / 2 + 40, 380), color=(1, 1, 1), width=0.8)
    cover.insert_textbox(pymupdf.Rect(48, 395, w - 48, 450), author, fontname="tiro", fontsize=15,
                         color=(0.92, 0.92, 0.92), align=pymupdf.TEXT_ALIGN_CENTER)
    page = doc.new_page(width=w, height=h)
    page.insert_textbox(pymupdf.Rect(48, 60, w - 48, h - 60),
                        f"About this book\n\n{title}\nby {author}\n\n{text}",
                        fontname="tiro", fontsize=12, color=(0.1, 0.1, 0.1))
    doc.set_metadata({"title": title, "author": author})
    doc.save(path)
    doc.close()


def main():
    os.makedirs(OUT, exist_ok=True)
    now = int(time.time() * 1000)
    root = uid("folder:Books")
    folders = {"": root}
    write_json(os.path.join(OUT, root + ".metadata"),
               {"visibleName": "Books", "type": "CollectionType", "parent": "", "deleted": False})
    for i, (folder, title, author, text) in enumerate(BOOKS):
        if folder not in folders:
            folders[folder] = uid("folder:" + folder)
            write_json(os.path.join(OUT, folders[folder] + ".metadata"),
                       {"visibleName": folder, "type": "CollectionType", "parent": root, "deleted": False})
        book = uid(title)
        make_pdf(os.path.join(OUT, book + ".pdf"), folder, title, author, text)
        write_json(os.path.join(OUT, book + ".metadata"), {
            "visibleName": title, "type": "DocumentType", "parent": folders[folder], "deleted": False,
            "lastOpened": str(now - i * 7_200_000),
        })
        write_json(os.path.join(OUT, book + ".content"), {
            "fileType": "pdf", "pageCount": 2,
            "documentMetadata": {"title": title, "authors": [author]},
        })
    print(f"{len(BOOKS)} demo books -> {OUT}")


if __name__ == "__main__":
    main()
