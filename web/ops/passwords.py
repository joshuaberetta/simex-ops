"""Generated passwords for the exercise's logins (People & logins): three common words and four
digits, "maple-river-stone-4821". Easy to read aloud from a slip and to type on a phone (lower-case
letters, digits and hyphens only), and long enough that guessing it online isn't practical: with
WORDS and DIGITS as they are, bits() is a little over 40 (the old word-word-NNN was under 18).

The words are short, common English nouns and adjectives, none of the scenario's, chosen to be
spelled the way they sound; no two of them are the same."""

import math
import secrets

N_WORDS = 3
DIGITS = 4

WORDS = """
acorn actor adult agent album alarm alley amber angle ankle apple april apron arrow atlas attic
autumn badge bagel baker balcony bamboo banana banjo barrel basil basket beach beacon bean bear
bedroom bell bench berry bicycle bird biscuit blanket blossom blue boat bonus book boot bottle
bowl box branch bread breeze brick bridge bronze brook broom brush bubble bucket buffalo bugle
bunny butter button cabin cable cactus cake camel camera camp canal candle canoe canvas canyon
captain car card cargo carpet carrot castle cat cedar cello chair chalk cheese cherry chess
chicken chimney circle city clay cliff clock cloud clover coach coast cobalt cocoa coconut coffee
coin comet compass cookie copper coral corner cotton couch country cousin cow crab cradle crane
crayon cricket crown crystal cub cup curtain cushion daisy dance dawn deer delta desert desk
diamond diary dinner dish doctor dog dolphin donkey door dragon drawer dream drum duck eagle
earth east echo eight elbow elephant ember emerald engine evening fabric falcon family farm
feather fence fern ferry festival fiddle field finger fish flag flame flute forest fork fossil
fountain fox frame friday frog frost fruit garden garlic gate gem giant ginger giraffe glass
globe glove goat gold goose grape grass green guitar hammer hamster hand harbor harp harvest hat
hazel heart hedge helmet hero hill hobby holiday honey hood horizon horse hotel house ice idea
igloo island ivory jacket jaguar jam january jasmine jeans jelly jewel jigsaw journey judge juice
july jungle kayak kettle key kitchen kite kitten kiwi koala ladder lagoon lake lamp lantern laptop
laundry lava lawn leaf lemon lesson letter lettuce library light lilac lily lime linen lion lizard
lobster lotus lunch magnet mango map maple marble march market meadow melon menu meteor midnight
milk mill mint mirror mitten monday monkey moon morning moss mountain mouse muffin museum music
napkin nectar needle nest nickel noodle north notebook number nutmeg oak oasis oat ocean october
office olive onion opera orange orbit orchard otter oven owl oyster paddle page paint palace palm
pancake panda paper parade park parrot pasta path peach peanut pear pebble pelican pencil penguin
pepper piano picnic pigeon pillow pilot pine pizza planet plate plum pocket poem pond pony popcorn
poppy postcard potato prairie present puddle pumpkin puppy purple puzzle quilt rabbit raccoon radio
rail rain rainbow raven record red reef ribbon rice ring river road robin robot rocket roof room
rope rose ruby sail salad salmon salt sand sandal satin saturn scarf school scooter sea season
seed seven shadow sheep shelf shell ship shirt shoe shoulder silk silver singer six skate sky
sled slipper snow soap sock sofa song soup south spark spider spinach spoon spring square squirrel
stable stamp star station steam stone storm story stove straw stream street sugar suit summer sun
sunday sunset swan sweater table tailor tangle teacup temple tent thread thumb ticket tiger timber
toast tomato tooth topaz torch tower town toy tractor trail train tree trumpet tulip tunnel turkey
turtle twelve twig umbrella uncle valley vanilla velvet village vine violet violin voyage wagon
walnut water wave weather west whale wheat wheel whisper willow wind window winter wolf wood wool
yard yellow yogurt zebra zero zipper
""".split()


def bits():
    """The entropy of a generated password, in bits."""
    return N_WORDS * math.log2(len(WORDS)) + DIGITS * math.log2(10)


def generate():
    """A new password: "maple-river-stone-4821"."""
    words = [secrets.choice(WORDS) for _ in range(N_WORDS)]
    return "-".join(words + [f"{secrets.randbelow(10 ** DIGITS):0{DIGITS}d}"])
